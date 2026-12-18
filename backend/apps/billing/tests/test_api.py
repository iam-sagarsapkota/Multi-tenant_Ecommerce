from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing import services
from apps.billing.models import Subscription
from apps.tenants.models import Tenant
from core.tenancy.context import tenant_context

from .factories import PlanFactory

pytestmark = pytest.mark.django_db
B = "/api/v1/merchant/billing"


def _invoice(ctx):
    Subscription.all_tenants.filter(pk=ctx.subscription.pk).update(
        period_end=timezone.now() + timedelta(days=3)
    )
    with tenant_context(ctx.tenant):
        services.billing_tick(tenant=ctx.tenant)
        return ctx.tenant and ctx.subscription.invoices.get()


def test_plans_list_only_public_plans_with_money_format(api, store_a):
    PlanFactory(code="secret", is_public=False)
    body = api.get(f"{B}/plans/", **store_a.headers()).json()
    assert store_a.subscription.plan.code in {p["code"] for p in body}
    assert "secret" not in {p["code"] for p in body}
    assert body[0]["price_monthly"] == {"amount": 100000, "currency": "NPR", "formatted": "Rs. 1,000.00"}


def test_subscription_endpoint(api, store_a):
    body = api.get(f"{B}/subscription/", **store_a.headers()).json()
    assert body["status"] == "active" and body["plan"]["code"] == store_a.subscription.plan.code
    # Staff seats register in step 6; the store's only member is an owner, who doesn't use a seat.
    # Counters registered so far: staff (step 6), products and storage_mb (step 7), in limit order.
    assert body["usage"] == [
        {"resource": "products", "current": 0, "limit": None},
        {"resource": "staff", "current": 0, "limit": None},
        {"resource": "storage_mb", "current": 0, "limit": None},
    ]


def test_change_plan_endpoint(api, store_a):
    PlanFactory(code="mini", price_monthly=10_000)
    resp = api.post(
        f"{B}/subscription/change-plan/",
        {"plan_code": "mini", "interval": "monthly"},
        format="json",
        **store_a.headers(),
    )
    assert resp.status_code == 200 and resp.json()["scheduled_plan"]["code"] == "mini"


def test_invoices_list_detail_and_cursor_pagination(api, store_a):
    inv = _invoice(store_a)
    body = api.get(f"{B}/invoices/", {"page_size": 1}, **store_a.headers()).json()
    assert body["results"][0]["number"] == inv.number and "next" in body
    detail = api.get(f"{B}/invoices/{inv.pk}/", **store_a.headers()).json()
    assert detail["total"]["formatted"] == "Rs. 1,130.00" and detail["vat"]["amount"] == 13000


def test_invoice_pdf_requires_platform_details(api, store_a, settings):
    inv = _invoice(store_a)
    settings.PLATFORM_BILLING = {"legal_name": "", "pan_vat_no": "", "address": ""}
    resp = api.get(f"{B}/invoices/{inv.pk}/pdf/", **store_a.headers())
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "platform_details_missing"

    settings.PLATFORM_BILLING = {
        "legal_name": "Platform Pvt. Ltd.",
        "pan_vat_no": "600000000",
        "address": "Kathmandu",
    }
    resp = api.get(f"{B}/invoices/{inv.pk}/pdf/", **store_a.headers())
    assert resp.status_code == 200 and resp["Content-Type"] == "application/pdf"
    assert resp.content.startswith(b"%PDF") and inv.number in resp["Content-Disposition"]


def test_expired_store_is_read_only_except_billing(api, store_a):
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="expired")
    details = {"name": "X", "contact_email": "x@x.np", "contact_phone": "9800000000"}
    blocked = api.put(
        "/api/v1/merchant/onboarding/store-details/", details, format="json", **store_a.headers()
    )
    assert blocked.status_code == 402 and blocked.json()["error"]["code"] == "subscription_expired"
    assert api.get("/api/v1/merchant/onboarding/", **store_a.headers()).status_code == 200
    PlanFactory(code="mini")
    resp = api.post(
        f"{B}/subscription/change-plan/",
        {"plan_code": "mini", "interval": "monthly"},
        format="json",
        **store_a.headers(),
    )
    assert resp.json()["error"]["code"] == "subscription_not_active"  # reached the billing service


def test_suspended_store_is_read_only(api, store_a):
    Tenant.objects.filter(pk=store_a.tenant.pk).update(status="suspended")
    resp = api.post("/api/v1/merchant/onboarding/publish/", **store_a.headers())
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "store_suspended"


def test_storefront_closes_when_subscription_expires(api, store_a):
    from apps.tenants.tests.factories import TenantDomainFactory

    TenantDomainFactory(tenant=store_a.tenant, domain="open.localhost")
    get = lambda: api.get("/api/v1/store/info/", HTTP_HOST="open.localhost").json()["is_open"]  # noqa: E731
    assert get() is True
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="past_due")
    assert get() is True  # grace period: still open
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="expired")
    assert get() is False


def test_cancel_and_resume_endpoints_and_cancelled_store_is_read_only(api, store_a):
    from apps.tenants.tests.factories import TenantDomainFactory

    resp = api.post(f"{B}/subscription/cancel/", **store_a.headers())
    assert resp.status_code == 200 and resp.json()["cancel_at_period_end"] is True
    resp = api.post(f"{B}/subscription/resume/", **store_a.headers())
    assert resp.json()["cancel_at_period_end"] is False

    TenantDomainFactory(tenant=store_a.tenant, domain="gone.localhost")
    Subscription.all_tenants.filter(pk=store_a.subscription.pk).update(status="cancelled")
    assert api.get("/api/v1/store/info/", HTTP_HOST="gone.localhost").json()["is_open"] is False
    blocked = api.post("/api/v1/merchant/onboarding/publish/", **store_a.headers())
    assert blocked.status_code == 402 and blocked.json()["error"]["code"] == "subscription_cancelled"
    assert api.post(f"{B}/subscription/cancel/", **store_a.headers()).status_code == 409
    PlanFactory(code="back")
    body = {"plan_code": "back", "interval": "monthly"}
    assert (
        api.post(f"{B}/subscription/change-plan/", body, format="json", **store_a.headers()).status_code
        == 200
    )
