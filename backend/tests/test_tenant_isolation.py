"""Tenant isolation harness (PRD §10.1, §12).

Every merchant route must have a case here. A case seeds store A with a marker string unique to A
and returns requests aimed at A's data. Store B's member sends them with B's X-Tenant-ID: the
response must not contain the marker (any non-5xx status is fine, e.g. 404 or B's own 422).
Sending A's X-Tenant-ID must be refused with 403.
Later steps add one entry per new endpoint; test_every_merchant_route_has_a_case enforces it.
"""

from collections.abc import Callable
from typing import Any

import pytest
from django.urls import URLPattern, URLResolver, get_resolver

from apps.tenants import services as tenants

pytestmark = pytest.mark.django_db

Req = tuple[str, str, str, dict[str, Any] | None]  # method, url, marker, json body


def _store_details(a) -> list[Req]:
    tenants.update_store_details(
        tenant=a.tenant,
        actor=a.user,
        name="Secret A Store",
        contact_email="secret-a@a.np",
        contact_phone="9800000001",
    )
    url = "/api/v1/merchant/onboarding/store-details/"
    body = {"name": "B", "contact_email": "b@b.np", "contact_phone": "9800000002"}
    return [("get", url, "secret-a", None), ("put", url, "secret-a", body)]


def _invoice(a) -> list[Req]:
    from datetime import timedelta

    from django.utils import timezone

    from apps.billing import services as billing
    from apps.billing.models import Subscription
    from core.tenancy.context import tenant_context

    Subscription.all_tenants.filter(pk=a.subscription.pk).update(
        period_end=timezone.now() + timedelta(days=1)
    )
    with tenant_context(a.tenant):
        billing.billing_tick(tenant=a.tenant)
        inv = a.subscription.invoices.get()
    base = f"/api/v1/merchant/billing/invoices/{inv.pk}/"
    return [("get", base, inv.number, None), ("get", f"{base}pdf/", inv.number, None)]


def _staff(a) -> dict[str, list[Req]]:
    """A custom role and a pending invitation in store A, each with an A-only marker."""
    from apps.tenants import staff
    from core.tenancy.context import tenant_context

    with tenant_context(a.tenant):
        role = staff.create_role(
            tenant=a.tenant, actor=a.user, name="Secret A Role", permissions=["orders.view"]
        )
        member = staff.invite(tenant=a.tenant, actor=a.user, email="secret-a-invite@a.np", role_id=role.pk)
    s = "/api/v1/merchant/staff"
    role_body = {"name": "B role", "permissions": ["orders.view"]}
    return {
        "roles": [
            ("get", f"{s}/roles/", "Secret A Role", None),
            ("post", f"{s}/roles/", "Secret A", role_body),
        ],
        "role": [
            ("put", f"{s}/roles/{role.pk}/", "Secret A", role_body),
            ("delete", f"{s}/roles/{role.pk}/", "Secret A", None),
        ],
        "members": [("get", f"{s}/members/", "secret-a-invite", None)],
        "member": [
            ("patch", f"{s}/members/{member.pk}/", "secret-a", {"role_id": str(role.pk)}),
            ("delete", f"{s}/members/{member.pk}/", "secret-a", None),
        ],
        "invite": [("post", f"{s}/invitations/", "Secret A", {"email": "x@b.np", "role_id": str(role.pk)})],
    }


# route -> builder(store_a) -> requests
def _get(url: str) -> Callable[..., list[Req]]:
    return lambda a: [("get", url, str(a.tenant.pk), None)]


CASES: dict[str, Callable[..., list[Req]]] = {
    "api/v1/merchant/tenant/": lambda a: [("get", "/api/v1/merchant/tenant/", str(a.tenant.pk), None)],
    "api/v1/merchant/onboarding/": lambda a: [
        ("get", "/api/v1/merchant/onboarding/", str(a.tenant.pk), None)
    ],
    "api/v1/merchant/onboarding/store-details/": _store_details,
    "api/v1/merchant/onboarding/publish/": lambda a: [
        ("post", "/api/v1/merchant/onboarding/publish/", str(a.tenant.pk), None)
    ],
    "api/v1/merchant/billing/plans/": _get("/api/v1/merchant/billing/plans/"),
    "api/v1/merchant/billing/subscription/": lambda a: [
        ("get", "/api/v1/merchant/billing/subscription/", str(a.subscription.pk), None)
    ],
    "api/v1/merchant/billing/subscription/change-plan/": lambda a: [
        (
            "post",
            "/api/v1/merchant/billing/subscription/change-plan/",
            str(a.subscription.pk),
            {"plan_code": a.subscription.plan.code, "interval": "monthly"},
        )
    ],
    "api/v1/merchant/billing/subscription/cancel/": lambda a: [
        ("post", "/api/v1/merchant/billing/subscription/cancel/", str(a.subscription.pk), None)
    ],
    "api/v1/merchant/billing/subscription/resume/": lambda a: [
        ("post", "/api/v1/merchant/billing/subscription/resume/", str(a.subscription.pk), None)
    ],
    "api/v1/merchant/billing/invoices/": lambda a: [
        ("get", "/api/v1/merchant/billing/invoices/", _invoice(a)[0][2], None)  # marker: A's invoice number
    ],
    "api/v1/merchant/billing/invoices/<uuid:pk>/": lambda a: _invoice(a)[:1],
    "api/v1/merchant/billing/invoices/<uuid:pk>/pdf/": lambda a: _invoice(a)[1:],
    "api/v1/merchant/staff/permissions/": _get("/api/v1/merchant/staff/permissions/"),
    "api/v1/merchant/staff/roles/": lambda a: _staff(a)["roles"],
    "api/v1/merchant/staff/roles/<uuid:pk>/": lambda a: _staff(a)["role"],
    "api/v1/merchant/staff/members/": lambda a: _staff(a)["members"],
    "api/v1/merchant/staff/members/<uuid:pk>/": lambda a: _staff(a)["member"],
    "api/v1/merchant/staff/invitations/": lambda a: _staff(a)["invite"],
}


def _routes(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _routes(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern)


def test_every_merchant_route_has_a_case():
    merchant = {r for r in _routes(get_resolver().url_patterns) if r.startswith("api/v1/merchant/")}
    assert merchant - CASES.keys() == set(), "add an isolation case for each new merchant route"


@pytest.mark.parametrize("route", sorted(CASES))
def test_other_tenant_cannot_reach_data(api, store_a, store_b, route):
    for method, url, marker, body in CASES[route](store_a):
        own = getattr(api, method)(url, body, format="json", **store_b.headers())
        assert own.status_code < 500 and own.status_code != 403, own.content
        assert marker not in own.content.decode()

        forged = getattr(api, method)(url, body, format="json", **store_b.headers(tenant=store_a.tenant))
        assert forged.status_code == 403
