"""FR-BIL-01..07: plans, trial, renewal invoices, grace period, plan changes, limits, PDF."""

from datetime import UTC, datetime, timedelta

import pytest
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from freezegun import freeze_time

from apps.billing import limits, services
from apps.billing.models import Subscription, SubscriptionInvoice
from apps.billing.tasks import run_billing
from apps.tenants.models import Tenant
from core.api.exceptions import ApiError
from core.audit.models import AuditLog
from core.tenancy.context import tenant_context

from .factories import NO_LIMITS, PlanFactory

pytestmark = pytest.mark.django_db
T0 = datetime(2026, 3, 1, 6, 0, tzinfo=UTC)
DAY = timedelta(days=1)


@pytest.fixture(autouse=True)
def _emails_send_immediately(monkeypatch):
    """Billing emails are queued on commit; the test transaction never commits."""
    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, *args, **kwargs: func())


@pytest.fixture
def trial(store_a, trial_plan):
    """store_a on a fresh 14-day trial that started at T0."""
    Subscription.all_tenants.filter(tenant=store_a.tenant).delete()
    with tenant_context(store_a.tenant):
        services.start_trial(tenant=store_a.tenant, now=T0)
    return store_a


def tick(ctx, at):
    with tenant_context(ctx.tenant):
        services.billing_tick(tenant=ctx.tenant, now=at)
        return Subscription.objects.select_related("plan").get()


def invoices(ctx):
    with tenant_context(ctx.tenant):
        return list(SubscriptionInvoice.objects.order_by("created_at"))


def pay(ctx, invoice, at):
    with tenant_context(ctx.tenant):
        return services.mark_invoice_paid(invoice=invoice, payment_reference="ESW-123", now=at)


@pytest.fixture
def limited(monkeypatch):
    """Register a fake 'products' counter; tests set .value."""

    class Counter:
        value = 0

    monkeypatch.setitem(limits._counters, "products", lambda tenant: Counter.value)
    return Counter


# --- plans ---------------------------------------------------------------------------------


def test_plan_limits_are_validated():
    PlanFactory.build(limits=dict(NO_LIMITS)).clean()
    for bad in (
        {**NO_LIMITS, "products": -1},
        {**NO_LIMITS, "custom_domain": "yes"},
        {k: v for k, v in NO_LIMITS.items() if k != "staff"},
        {**NO_LIMITS, "extra": 1},
        {**NO_LIMITS, "products": True},
    ):
        with pytest.raises(ValidationError):
            PlanFactory.build(limits=bad).clean()


def test_only_one_trial_plan(trial_plan):
    with pytest.raises(Exception, match="one_trial_plan"):
        PlanFactory(is_trial=True)


# --- FR-BIL-03 / 04: trial -> invoice -> past_due -> expired --------------------------------


def test_full_lifecycle_when_nobody_pays(trial, settings):
    sub = tick(trial, T0 + 6 * DAY)
    assert invoices(trial) == [] and sub.status == "trialing"

    sub = tick(trial, T0 + 7 * DAY)  # 7 days before trial end
    [inv] = invoices(trial)
    assert (inv.kind, inv.plan.code, inv.interval) == ("renewal", "trial", "monthly")
    assert (inv.amount, inv.vat, inv.total) == (100_000, 13_000, 113_000)  # VAT added on top
    assert inv.number == "SUB-2026-000001" and inv.due_at == sub.period_end == T0 + 14 * DAY
    assert inv.period_start == T0 + 14 * DAY
    assert mail.outbox[-1].subject == "Invoice SUB-2026-000001 is due"

    tick(trial, T0 + 8 * DAY)
    assert len(invoices(trial)) == 1  # idempotent

    sent = len(mail.outbox)
    sub = tick(trial, T0 + 14 * DAY)
    assert sub.status == "past_due" and sub.grace_reminders_sent == [0]
    for day, expected in ((1, [0]), (3, [0, 3]), (5, [0, 3]), (6, [0, 3, 6])):
        sub = tick(trial, T0 + (14 + day) * DAY)
        assert sub.grace_reminders_sent == expected
    assert [m.subject for m in mail.outbox[sent:]] == ["Payment overdue"] * 3

    sub = tick(trial, T0 + 21 * DAY - timedelta(seconds=1))
    assert sub.status == "past_due"
    sub = tick(trial, T0 + 21 * DAY)
    assert sub.status == "expired"
    assert mail.outbox[-1].subject == "Your store subscription has expired"
    assert list(AuditLog.objects.filter(action__startswith="billing.").values_list("action", flat=True)) == [
        "billing.past_due",
        "billing.expired",
    ]


def test_missed_reminder_days_send_one_email(trial):
    tick(trial, T0 + 7 * DAY)
    sent = len(mail.outbox)
    sub = tick(trial, T0 + 18 * DAY)  # first tick after day 0 and day 3
    assert sub.status == "past_due" and sub.grace_reminders_sent == [0, 3]
    assert len(mail.outbox) == sent + 1


def test_paying_early_rolls_into_the_next_period_at_period_end(trial):
    tick(trial, T0 + 7 * DAY)
    [inv] = invoices(trial)
    pay(trial, inv, T0 + 8 * DAY)
    assert tick(trial, T0 + 10 * DAY).status == "trialing"  # trial continues until its end

    sub = tick(trial, T0 + 14 * DAY)
    assert sub.status == "active"
    assert (sub.period_start, sub.period_end) == (T0 + 14 * DAY, datetime(2026, 4, 15, 6, 0, tzinfo=UTC))


def test_paying_during_grace_restores_the_period_without_a_gap(trial):
    tick(trial, T0 + 7 * DAY)
    tick(trial, T0 + 16 * DAY)
    [inv] = invoices(trial)
    pay(trial, inv, T0 + 17 * DAY)
    with tenant_context(trial.tenant):
        sub = Subscription.objects.get()
    assert sub.status == "active" and sub.period_start == T0 + 14 * DAY and sub.grace_reminders_sent == []


def test_paying_after_expiry_starts_a_full_period_from_payment(trial):
    tick(trial, T0 + 7 * DAY)
    tick(trial, T0 + 22 * DAY)
    [inv] = invoices(trial)
    paid_at = T0 + 30 * DAY
    inv = pay(trial, inv, paid_at)
    with tenant_context(trial.tenant):
        sub = Subscription.objects.get()
    assert sub.status == "active" and (sub.period_start, inv.period_start) == (paid_at, paid_at)
    assert sub.period_end == inv.period_end == datetime(2026, 4, 30, 6, 0, tzinfo=UTC)


def test_paying_twice_is_idempotent_and_void_invoices_cannot_be_paid(trial):
    tick(trial, T0 + 7 * DAY)
    [inv] = invoices(trial)
    pay(trial, inv, T0 + 8 * DAY)
    assert pay(trial, inv, T0 + 9 * DAY).paid_at == T0 + 8 * DAY
    SubscriptionInvoice.all_tenants.filter(pk=inv.pk).update(status="void")
    with pytest.raises(ApiError, match="cancelled"):
        pay(trial, inv, T0 + 9 * DAY)


# --- FR-BIL-05: plan changes ---------------------------------------------------------------


def change(ctx, code, interval="monthly", at=T0):
    with tenant_context(ctx.tenant):
        return services.change_plan(
            tenant=ctx.tenant, actor=ctx.user, plan_code=code, interval=interval, now=at
        )


def test_plan_chosen_during_trial_applies_at_trial_end(trial):
    PlanFactory(code="growth", price_monthly=250_000, price_yearly=2_500_000)
    sub = change(trial, "growth", "yearly", T0 + DAY)
    assert (sub.plan.code, sub.scheduled_plan.code, sub.scheduled_interval) == ("trial", "growth", "yearly")
    tick(trial, T0 + 7 * DAY)
    [inv] = invoices(trial)
    assert (inv.plan.code, inv.interval, inv.amount) == ("growth", "yearly", 2_500_000)
    pay(trial, inv, T0 + 8 * DAY)
    sub = tick(trial, T0 + 14 * DAY)
    assert (sub.plan.code, sub.interval, sub.scheduled_plan) == ("growth", "yearly", None)
    assert sub.period_end == datetime(2027, 3, 15, 6, 0, tzinfo=UTC)


def test_upgrade_applies_now_with_prorated_invoice(store_a):
    cheap = store_a.subscription.plan  # Rs. 1,000 / month
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(
        period_start=T0, period_end=T0 + 30 * DAY
    )
    PlanFactory(code="pro", price_monthly=400_000)
    sub = change(store_a, "pro", at=T0 + 20 * DAY)  # 10 of 30 days left
    assert sub.plan.code == "pro" and sub.plan != cheap
    [inv] = invoices(store_a)
    assert (inv.kind, inv.amount, inv.vat) == ("upgrade", 100_000, 13_000)  # (4000-1000) * 1/3
    assert (inv.period_start, inv.period_end, inv.due_at) == (T0 + 20 * DAY, T0 + 30 * DAY, T0 + 27 * DAY)
    assert inv.previous_plan == cheap
    assert AuditLog.objects.get(action="billing.plan_changed").changes["plan"][1] == "pro"


def test_downgrade_waits_for_period_end_and_replaces_the_open_renewal(store_a):
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(
        period_start=T0, period_end=T0 + 30 * DAY
    )
    tick(store_a, T0 + 24 * DAY)
    [old] = invoices(store_a)
    PlanFactory(code="mini", price_monthly=50_000)
    sub = change(store_a, "mini", at=T0 + 25 * DAY)
    assert sub.plan != sub.scheduled_plan and sub.scheduled_plan.code == "mini"
    old.refresh_from_db()
    assert old.status == "void"
    tick(store_a, T0 + 25 * DAY)
    new = invoices(store_a)[-1]
    assert (new.plan.code, new.amount, new.status) == ("mini", 50_000, "open")


def test_downgrade_is_blocked_when_usage_exceeds_the_new_limits(store_a, limited):
    PlanFactory(code="mini", price_monthly=50_000, limits={**NO_LIMITS, "products": 10})
    limited.value = 11
    with pytest.raises(ApiError) as err:
        change(store_a, "mini")
    assert err.value.get_codes() == "downgrade_blocked"
    assert err.value.details == {"products": {"limit": 10, "current": 11}}
    limited.value = 10
    assert change(store_a, "mini").scheduled_plan.code == "mini"


def test_returning_to_the_current_plan_clears_the_schedule(store_a):
    PlanFactory(code="mini", price_monthly=50_000)
    change(store_a, "mini")
    assert change(store_a, store_a.subscription.plan.code).scheduled_plan is None


def test_plan_change_rejected_when_not_active_or_unknown(store_a):
    with pytest.raises(Exception, match="Unknown plan"):
        change(store_a, "nope")
    PlanFactory(code="hidden", is_public=False)
    with pytest.raises(Exception, match="Unknown plan"):
        change(store_a, "hidden")
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="past_due")
    PlanFactory(code="other")
    with pytest.raises(ApiError, match="outstanding"):
        change(store_a, "other")


def _on_30_day_period(ctx):
    Subscription.all_tenants.filter(pk=ctx.subscription.pk).update(period_start=T0, period_end=T0 + 30 * DAY)


def test_unpaid_upgrade_reverts_to_the_paid_plan_after_7_days(store_a):
    cheap = store_a.subscription.plan
    _on_30_day_period(store_a)
    PlanFactory(code="pro", price_monthly=400_000)
    change(store_a, "pro", at=T0 + 20 * DAY)
    assert tick(store_a, T0 + 26 * DAY).plan.code == "pro"  # renewal for pro issued on day 23
    assert [i.plan.code for i in invoices(store_a) if i.kind == "renewal"] == ["pro"]

    sub = tick(store_a, T0 + 27 * DAY)
    assert sub.plan == cheap and sub.status == "active"  # no lock-out
    upgrade, old_renewal, new_renewal = invoices(store_a)
    assert (upgrade.status, old_renewal.status) == ("void", "void")
    assert (new_renewal.plan, new_renewal.status, new_renewal.amount) == (cheap, "open", 100_000)
    assert AuditLog.objects.get(action="billing.upgrade_reverted").changes["plan"] == ["pro", cheap.code]
    assert any("Upgrade to" in m.subject for m in mail.outbox)
    with pytest.raises(ApiError, match="cancelled"):
        pay(store_a, upgrade, T0 + 28 * DAY)


def test_paid_upgrade_is_kept(store_a):
    _on_30_day_period(store_a)
    PlanFactory(code="pro", price_monthly=400_000)
    change(store_a, "pro", at=T0 + 20 * DAY)
    pay(store_a, invoices(store_a)[0], T0 + 22 * DAY)
    assert tick(store_a, T0 + 28 * DAY).plan.code == "pro"


def test_reselecting_an_upgrade_does_not_restart_the_7_days_and_downgrading_withdraws_it(store_a):
    cheap = store_a.subscription.plan
    _on_30_day_period(store_a)
    PlanFactory(code="pro", price_monthly=400_000)
    PlanFactory(code="max", price_monthly=900_000)
    change(store_a, "pro", at=T0 + 20 * DAY)
    change(store_a, "max", at=T0 + 21 * DAY)
    first, second = invoices(store_a)
    assert first.status == "void" and second.due_at == T0 + 27 * DAY
    assert second.previous_plan == cheap  # priced from the plan actually paid for
    assert second.amount == 240_000  # (9000-1000) * 9/30 days left

    sub = change(store_a, cheap.code, at=T0 + 22 * DAY)
    assert sub.plan == cheap and sub.scheduled_plan is None
    assert {i.status for i in invoices(store_a)} == {"void"}


def cancel(ctx, flag=True):
    with tenant_context(ctx.tenant):
        return services.set_cancel_at_period_end(tenant=ctx.tenant, actor=ctx.user, cancel=flag)


def test_cancelled_subscription_ends_at_period_end_without_invoices(store_a):
    _on_30_day_period(store_a)
    tick(store_a, T0 + 24 * DAY)
    [renewal] = invoices(store_a)
    assert cancel(store_a).cancel_at_period_end is True
    renewal.refresh_from_db()
    assert renewal.status == "void"
    assert tick(store_a, T0 + 29 * DAY).status == "active"  # stays open until the end
    assert [i.status for i in invoices(store_a)] == ["void"]  # no new renewal
    sub = tick(store_a, T0 + 30 * DAY)
    assert sub.status == "cancelled"
    assert (
        AuditLog.objects.filter(action__in=["billing.cancelled", "billing.subscription_ended"]).count() == 2
    )
    assert tick(store_a, T0 + 60 * DAY).status == "cancelled"  # no grace/expiry flow


def test_resume_before_period_end_restores_renewals(store_a):
    _on_30_day_period(store_a)
    cancel(store_a)
    assert cancel(store_a, False).cancel_at_period_end is False
    tick(store_a, T0 + 24 * DAY)
    assert [i.status for i in invoices(store_a)] == ["open"]


def test_trial_can_be_cancelled(trial):
    cancel(trial)
    assert tick(trial, T0 + 14 * DAY).status == "cancelled"
    assert invoices(trial) == []


def test_cancelled_store_resubscribes_by_paying_a_new_invoice(store_a):
    _on_30_day_period(store_a)
    cancel(store_a)
    tick(store_a, T0 + 30 * DAY)
    PlanFactory(code="pro", price_monthly=400_000)
    change(store_a, "pro", at=T0 + 40 * DAY)
    [inv] = invoices(store_a)
    assert (inv.kind, inv.plan.code, inv.due_at) == ("renewal", "pro", T0 + 40 * DAY)
    pay(store_a, inv, T0 + 41 * DAY)
    sub = tick(store_a, T0 + 41 * DAY)
    assert (sub.status, sub.plan.code, sub.period_start) == ("active", "pro", T0 + 41 * DAY)
    assert sub.cancel_at_period_end is False  # otherwise it would end again next period
    assert Subscription.all_tenants.get(pk=sub.pk).period_end == datetime(2026, 5, 11, 6, 0, tzinfo=UTC)


def test_cancel_after_paying_the_next_period_ends_after_that_period(store_a):
    _on_30_day_period(store_a)
    tick(store_a, T0 + 24 * DAY)
    pay(store_a, invoices(store_a)[0], T0 + 25 * DAY)
    cancel(store_a)
    sub = tick(store_a, T0 + 30 * DAY)
    assert (sub.status, sub.cancel_at_period_end) == ("active", True)  # paid month runs
    assert tick(store_a, sub.period_end).status == "cancelled"


def test_only_trial_or_active_can_cancel(store_a):
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="past_due")
    with pytest.raises(ApiError, match="Only a trial"):
        cancel(store_a)


# --- FR-BIL-06: limits ---------------------------------------------------------------------


def test_check_limit_counts_features_and_unlimited(store_a, limited):
    plan = store_a.subscription.plan
    plan.limits = {**NO_LIMITS, "products": 2, "custom_domain": False}
    plan.save()
    with tenant_context(store_a.tenant):
        limited.value = 1
        limits.check_limit(tenant=store_a.tenant, resource="products")
        limited.value = 2
        with pytest.raises(ApiError) as err:
            limits.check_limit(tenant=store_a.tenant, resource="products")
        assert err.value.status_code == 402 and err.value.get_codes() == "plan_limit_reached"
        assert err.value.details == {"resource": "products", "limit": 2, "current": 2}
        with pytest.raises(ApiError):
            limits.check_limit(tenant=store_a.tenant, resource="custom_domain")
        limits.check_limit(tenant=store_a.tenant, resource="custom_roles")
        plan.limits["products"] = None
        plan.save()
        limited.value = 10_000
        limits.check_limit(tenant=store_a.tenant, resource="products")
        with pytest.raises(LookupError):
            limits.check_limit(tenant=store_a.tenant, resource="orders_per_month")
    with pytest.raises(ValueError):
        limits.register_usage("bananas", lambda t: 0)


def test_check_limit_without_subscription(store_a):
    Subscription.all_tenants.all().delete()
    with tenant_context(store_a.tenant), pytest.raises(ApiError, match="no subscription"):
        limits.check_limit(tenant=store_a.tenant, resource="custom_domain")


# --- numbering, fan-out, ops command -------------------------------------------------------


def test_invoice_numbers_follow_the_nepal_calendar_year():
    assert services.next_invoice_number(datetime(2026, 12, 31, 18, 0, tzinfo=UTC)) == "SUB-2026-000001"
    assert services.next_invoice_number(datetime(2026, 12, 31, 18, 0, tzinfo=UTC)) == "SUB-2026-000002"
    # 18:15 UTC on 31 Dec is already 1 Jan in Kathmandu (UTC+5:45).
    assert services.next_invoice_number(datetime(2026, 12, 31, 18, 15, tzinfo=UTC)) == "SUB-2027-000001"


def test_run_billing_fans_out_to_every_open_store(store_a, store_b):
    for ctx in (store_a, store_b):
        Subscription.all_tenants.filter(pk=ctx.subscription.pk).update(period_end=T0)
    Tenant.objects.filter(pk=store_b.tenant.pk).update(status="closed")
    with freeze_time(T0):
        assert run_billing.delay().get() == 1
    assert len(invoices(store_a)) == 1 and invoices(store_b) == []


def test_mark_invoice_paid_command(trial):
    tick(trial, T0 + 7 * DAY)
    [inv] = invoices(trial)
    call_command("mark_invoice_paid", inv.number, reference="BANK-42")
    inv.refresh_from_db()
    assert inv.status == "paid" and inv.payment_reference == "BANK-42"
    with pytest.raises(Exception, match="No invoice"):
        call_command("mark_invoice_paid", "SUB-1999-000001", reference="x")
