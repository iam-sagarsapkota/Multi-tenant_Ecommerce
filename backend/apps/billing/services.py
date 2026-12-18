"""Subscriptions and billing (FR-BIL-01..07).

Decisions confirmed with the user (PRD left them open):
- the trial runs on the plan the super admin marks `is_trial`;
- plan prices exclude VAT, invoices add 13%;
- a trial with no plan chosen renews on the trial plan, monthly;
- invoice numbers are SUB-<year>-<6 digits>, one platform-wide sequence per calendar year (Nepal time).
"""

from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from dateutil.relativedelta import relativedelta
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.tasks import send_email
from apps.tenants.models import Tenant
from core.api.exceptions import ApiError
from core.audit import services as audit
from core.money import format_npr

from . import limits
from .models import (
    COUNT_LIMITS,
    Interval,
    InvoiceSequence,
    Subscription,
    SubscriptionInvoice,
    SubscriptionPlan,
)

TRIAL_DAYS = 14  # FR-BIL-02
RENEWAL_LEAD = timedelta(days=7)  # FR-BIL-03
GRACE = timedelta(days=7)  # FR-BIL-04
REMINDER_DAYS = (0, 3, 6)  # FR-BIL-04
NEPAL = ZoneInfo("Asia/Kathmandu")


def add_interval(start: datetime, interval: str) -> datetime:
    return start + (relativedelta(years=1) if interval == Interval.YEARLY else relativedelta(months=1))


def next_invoice_number(now: datetime) -> str:
    year = timezone.localtime(now, NEPAL).year
    with transaction.atomic():
        InvoiceSequence.objects.get_or_create(year=year)
        seq = InvoiceSequence.objects.select_for_update().get(year=year)
        seq.last += 1
        seq.save(update_fields=["last"])
    return f"SUB-{year}-{seq.last:06d}"


def _email_owner(tenant: Tenant, subject: str, body: str) -> None:
    to = tenant.owner.email
    transaction.on_commit(lambda: send_email.delay(to=to, subject=subject, body=body))


# --- trial ---------------------------------------------------------------------------------


def start_trial(*, tenant: Tenant, now: datetime | None = None) -> Subscription:
    """FR-BIL-02: 14-day trial on the admin-chosen trial plan, no payment details needed."""
    plan = SubscriptionPlan.objects.filter(is_trial=True).first()
    if plan is None:
        raise ApiError(
            "trial_plan_missing",
            "Sign-up is not available yet. Please try again later.",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    now = now or timezone.now()
    end = now + timedelta(days=TRIAL_DAYS)
    return Subscription.objects.create(
        tenant=tenant,
        plan=plan,
        interval=Interval.MONTHLY,
        status=Subscription.Status.TRIALING,
        period_start=now,
        period_end=end,
        trial_ends_at=end,
    )


# --- invoices ------------------------------------------------------------------------------


def _create_invoice(
    *,
    sub: Subscription,
    kind: str,
    plan: SubscriptionPlan,
    interval: str,
    period_start: datetime,
    period_end: datetime,
    amount: int,
    due_at: datetime,
    now: datetime,
    previous_plan: SubscriptionPlan | None = None,
) -> SubscriptionInvoice:
    invoice = SubscriptionInvoice.objects.create(
        tenant=sub.tenant,
        subscription=sub,
        number=next_invoice_number(now),
        kind=kind,
        plan=plan,
        interval=interval,
        period_start=period_start,
        period_end=period_end,
        amount=amount,
        due_at=due_at,
        previous_plan=previous_plan,
    )
    due = timezone.localtime(due_at, NEPAL).strftime("%d %b %Y")
    _email_owner(
        sub.tenant,
        f"Invoice {invoice.number} is due",
        f"Your {plan.name} invoice {invoice.number} for {format_npr(invoice.total)} "
        f"(incl. VAT) is due on {due}.",
    )
    return invoice


def _renewal_invoice(sub: Subscription) -> SubscriptionInvoice | None:
    return (
        SubscriptionInvoice.objects.filter(
            subscription=sub,
            kind=SubscriptionInvoice.Kind.RENEWAL,
            period_start=sub.period_end,
        )
        .exclude(status=SubscriptionInvoice.Status.VOID)
        .first()
    )


def _void_open_renewal(sub: Subscription) -> None:
    SubscriptionInvoice.objects.filter(
        subscription=sub, kind=SubscriptionInvoice.Kind.RENEWAL, status=SubscriptionInvoice.Status.OPEN
    ).update(status=SubscriptionInvoice.Status.VOID)


def _withdraw_open_upgrade(sub: Subscription) -> SubscriptionInvoice | None:
    """Void an unpaid upgrade invoice and put the store back on the plan it paid for."""
    upgrade = (
        SubscriptionInvoice.objects.select_related("plan", "previous_plan")
        .filter(
            subscription=sub, kind=SubscriptionInvoice.Kind.UPGRADE, status=SubscriptionInvoice.Status.OPEN
        )
        .first()
    )
    if upgrade is None:
        return None
    upgrade.status = SubscriptionInvoice.Status.VOID
    upgrade.save(update_fields=["status", "updated_at"])
    if upgrade.previous_plan is not None and sub.plan_id == upgrade.plan_id:
        sub.plan = upgrade.previous_plan
        sub.save(update_fields=["plan", "updated_at"])
    return upgrade


def _start_period(sub: Subscription, invoice: SubscriptionInvoice, start: datetime) -> None:
    sub.plan = invoice.plan
    sub.interval = invoice.interval
    sub.period_start = start
    sub.period_end = add_interval(start, invoice.interval)
    sub.status = Subscription.Status.ACTIVE
    sub.scheduled_plan = None
    sub.scheduled_interval = ""
    sub.grace_reminders_sent = []
    sub.save()


# --- scheduled processing ------------------------------------------------------------------


def billing_tick(*, tenant: Tenant, now: datetime | None = None) -> None:
    """Advance one store's subscription; safe to run any number of times (Celery beat, hourly).

    trialing/active: renewal invoice 7 days before period end; at period end roll into the paid
    next period, else past_due. past_due: reminders on grace days 0, 3, 6; expired after 7 days.
    """
    now = now or timezone.now()
    with transaction.atomic():
        sub = (
            Subscription.objects.select_for_update()
            .select_related("plan", "tenant__owner")
            .filter(tenant=tenant)
            .first()
        )
        if sub is None:
            return
        overdue = SubscriptionInvoice.objects.filter(
            subscription=sub,
            kind=SubscriptionInvoice.Kind.UPGRADE,
            status=SubscriptionInvoice.Status.OPEN,
            due_at__lte=now,
        ).exists()
        if overdue and (upgrade := _withdraw_open_upgrade(sub)):
            # Confirmed rule: an unpaid upgrade gets the same 7 days, then the store goes back
            # to the plan it paid for (no lock-out). The renewal is re-issued for that plan.
            _void_open_renewal(sub)
            audit.record(
                action="billing.upgrade_reverted",
                target=sub,
                changes={"plan": [upgrade.plan.code, sub.plan.code], "invoice": upgrade.number},
            )
            _email_owner(
                sub.tenant,
                f"Upgrade to {upgrade.plan.name} cancelled",
                f"Invoice {upgrade.number} was not paid, so your store is back on the {sub.plan.name} plan.",
            )
        if sub.status in (Subscription.Status.TRIALING, Subscription.Status.ACTIVE):
            invoice = _renewal_invoice(sub)
            if invoice is None and now >= sub.period_end - RENEWAL_LEAD and not sub.cancel_at_period_end:
                plan = sub.scheduled_plan or sub.plan
                interval = sub.scheduled_interval or sub.interval
                invoice = _create_invoice(
                    sub=sub,
                    kind=SubscriptionInvoice.Kind.RENEWAL,
                    plan=plan,
                    interval=interval,
                    period_start=sub.period_end,
                    period_end=add_interval(sub.period_end, interval),
                    amount=plan.price(interval),
                    due_at=sub.period_end,
                    now=now,
                )
            if now >= sub.period_end:
                if invoice is not None and invoice.status == SubscriptionInvoice.Status.PAID:
                    _start_period(sub, invoice, start=sub.period_end)
                elif sub.cancel_at_period_end:
                    sub.status = Subscription.Status.CANCELLED
                    sub.save(update_fields=["status", "updated_at"])
                    audit.record(action="billing.subscription_ended", target=sub)
                    _email_owner(
                        sub.tenant,
                        "Your subscription has ended",
                        "As requested, your subscription ended. Your storefront is closed to orders and "
                        "your dashboard is read-only. Choose a plan in Billing to reopen.",
                    )
                else:
                    sub.status = Subscription.Status.PAST_DUE
                    sub.save(update_fields=["status", "updated_at"])
                    audit.record(action="billing.past_due", target=sub)

        if sub.status == Subscription.Status.PAST_DUE:
            if now >= sub.period_end + GRACE:
                sub.status = Subscription.Status.EXPIRED
                sub.save(update_fields=["status", "updated_at"])
                audit.record(action="billing.expired", target=sub)
                _email_owner(
                    sub.tenant,
                    "Your store subscription has expired",
                    "Your storefront is closed to orders and your dashboard is read-only. "
                    "Pay the outstanding invoice to reopen.",
                )
                return
            days_late = (now - sub.period_end) // timedelta(days=1)
            due_days = [d for d in REMINDER_DAYS if d <= days_late and d not in sub.grace_reminders_sent]
            if due_days:  # one email even if several reminder days were missed
                sub.grace_reminders_sent = [*sub.grace_reminders_sent, *due_days]
                sub.save(update_fields=["grace_reminders_sent", "updated_at"])
                left = (sub.period_end + GRACE - now).days
                _email_owner(
                    sub.tenant,
                    "Payment overdue",
                    f"Your subscription payment is overdue. "
                    f"Pay within {left} day(s) to keep your store open.",
                )


# --- payments ------------------------------------------------------------------------------


def mark_invoice_paid(
    *,
    invoice: SubscriptionInvoice,
    actor: User | None = None,
    payment_reference: str = "",
    now: datetime | None = None,
) -> SubscriptionInvoice:
    """Record payment of an invoice (manually for now: FR-ADM-02; gateways arrive in step 12).

    A paid renewal reactivates a past_due store for the period it covers. An expired or cancelled
    store restarts with a full period from the payment date (confirmed rule).
    """
    now = now or timezone.now()
    with transaction.atomic():
        invoice = SubscriptionInvoice.objects.select_for_update().get(pk=invoice.pk)
        if invoice.status == SubscriptionInvoice.Status.PAID:
            return invoice
        if invoice.status == SubscriptionInvoice.Status.VOID:
            raise ApiError(
                "invoice_void", "This invoice was cancelled.", status_code=status.HTTP_409_CONFLICT
            )
        sub = Subscription.objects.select_for_update().get(pk=invoice.subscription_id)
        is_next_period = (
            invoice.kind == SubscriptionInvoice.Kind.RENEWAL and invoice.period_start == sub.period_end
        )
        lapsed = (Subscription.Status.EXPIRED, Subscription.Status.CANCELLED)
        if is_next_period and sub.status in lapsed:
            invoice.period_start, invoice.period_end = now, add_interval(now, invoice.interval)
        invoice.status = SubscriptionInvoice.Status.PAID
        invoice.paid_at = now
        invoice.payment_reference = payment_reference
        invoice.save()
        if is_next_period and sub.status in lapsed:
            sub.cancel_at_period_end = False  # resubscribing undoes the old cancellation
        if is_next_period and sub.status in (Subscription.Status.PAST_DUE, *lapsed):
            _start_period(sub, invoice, start=invoice.period_start)
        audit.record(
            action="billing.invoice_paid",
            actor=actor,
            target=invoice,
            changes={"status": ["open", "paid"], "reference": payment_reference},
        )
    return invoice


# --- plan changes --------------------------------------------------------------------------


def _usage_problems(tenant: Tenant, plan: SubscriptionPlan) -> dict[str, dict[str, int]]:
    used = limits.usage(tenant)
    return {
        resource: {"limit": plan.limits[resource], "current": used[resource]}
        for resource in COUNT_LIMITS
        if resource in used
        and plan.limits.get(resource) is not None
        and used[resource] > plan.limits[resource]
    }


def change_plan(
    *, tenant: Tenant, actor: User, plan_code: str, interval: str, now: datetime | None = None
) -> Subscription:
    """FR-BIL-05. Upgrade (same billing period, higher price): applies now, prorated invoice.
    Anything else (downgrade, same price, other billing period) and any choice made during the
    trial: applies at period end. Blocked if current usage exceeds the new plan's limits.
    An unpaid upgrade is withdrawn first, so changes are priced from the plan the store paid for.
    A cancelled store choosing a plan gets an invoice; paying it starts a new period."""
    now = now or timezone.now()
    plan = SubscriptionPlan.objects.filter(code=plan_code, is_public=True).first()
    if plan is None:
        raise ValidationError({"plan_code": ["Unknown plan."]})
    with transaction.atomic():
        sub = (
            Subscription.objects.select_for_update()
            .select_related("plan", "tenant__owner")
            .get(tenant=tenant)
        )
        allowed = (Subscription.Status.TRIALING, Subscription.Status.ACTIVE, Subscription.Status.CANCELLED)
        if sub.status not in allowed:
            raise ApiError(
                "subscription_not_active",
                "Pay the outstanding invoice before changing plans.",
                status_code=status.HTTP_409_CONFLICT,
            )
        if problems := _usage_problems(tenant, plan):
            raise ApiError(
                "downgrade_blocked",
                "Your store uses more than this plan allows.",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                details=problems,
            )
        before = {
            "plan": sub.plan.code,
            "interval": sub.interval,
            "scheduled": sub.scheduled_plan.code if sub.scheduled_plan else None,
        }
        if sub.status == Subscription.Status.CANCELLED:
            _void_open_renewal(sub)
            _create_invoice(
                sub=sub,
                kind=SubscriptionInvoice.Kind.RENEWAL,
                plan=plan,
                interval=interval,
                period_start=sub.period_end,  # moved to the payment date when paid
                period_end=add_interval(sub.period_end, interval),
                amount=plan.price(interval),
                due_at=now,
                now=now,
            )
            audit.record(
                action="billing.resubscribe_requested",
                actor=actor,
                target=sub,
                changes={"plan": plan.code, "interval": interval},
            )
            return sub
        withdrawn = _withdraw_open_upgrade(sub)
        old_price, new_price = sub.plan.price(sub.interval), plan.price(interval)
        is_upgrade = (
            sub.status == Subscription.Status.ACTIVE and interval == sub.interval and new_price > old_price
        )
        if is_upgrade:
            remaining = (sub.period_end - now) / (sub.period_end - sub.period_start)
            prorated = int(
                (Decimal(new_price - old_price) * Decimal(remaining)).quantize(
                    Decimal(1), rounding=ROUND_HALF_UP
                )
            )
            _create_invoice(
                sub=sub,
                kind=SubscriptionInvoice.Kind.UPGRADE,
                plan=plan,
                interval=interval,
                period_start=now,
                period_end=sub.period_end,
                amount=prorated,
                # Confirmed: 7 days like renewals, then reverted. A replacement upgrade keeps the
                # first one's due date, so re-selecting can't restart the clock.
                due_at=withdrawn.due_at if withdrawn else now + GRACE,
                now=now,
                previous_plan=sub.plan,
            )
            sub.plan = plan
            sub.scheduled_plan, sub.scheduled_interval = None, ""
        elif plan == sub.plan and interval == sub.interval:
            sub.scheduled_plan, sub.scheduled_interval = None, ""  # back to the current plan
        else:
            sub.scheduled_plan, sub.scheduled_interval = plan, interval
        sub.save()
        _void_open_renewal(sub)  # the next tick re-issues it for the plan that will apply
        after = {
            "plan": sub.plan.code,
            "interval": sub.interval,
            "scheduled": sub.scheduled_plan.code if sub.scheduled_plan else None,
        }
        audit.record(
            action="billing.plan_changed",
            actor=actor,
            target=sub,
            changes={k: [before[k], after[k]] for k in after if before[k] != after[k]},
        )
    return sub


# --- cancellation (confirmed rule: at period end) -------------------------------------------


def set_cancel_at_period_end(*, tenant: Tenant, actor: User, cancel: bool) -> Subscription:
    """Cancel: no further renewal invoices; the store stays open until the period ends, then
    the subscription becomes `cancelled`. Resume (cancel=False) undoes it before then."""
    with transaction.atomic():
        sub = (
            Subscription.objects.select_for_update()
            .select_related("plan", "tenant__owner")
            .get(tenant=tenant)
        )
        if sub.status not in (Subscription.Status.TRIALING, Subscription.Status.ACTIVE):
            raise ApiError(
                "subscription_not_active",
                "Only a trial or active subscription can be cancelled or resumed.",
                status_code=status.HTTP_409_CONFLICT,
            )
        if sub.cancel_at_period_end == cancel:
            return sub
        sub.cancel_at_period_end = cancel
        sub.save(update_fields=["cancel_at_period_end", "updated_at"])
        if cancel:
            _void_open_renewal(sub)  # a paid one stays: that period still runs, then it ends
        audit.record(
            action="billing.cancelled" if cancel else "billing.resumed",
            actor=actor,
            target=sub,
            changes={"cancel_at_period_end": [not cancel, cancel]},
        )
    return sub
