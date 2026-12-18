"""FR-TEN-01 / FR-TEN-02: merchant sign-up and slug rules."""

from datetime import timedelta

import pytest
from django.core import mail

from apps.accounts.api.views import REFRESH_COOKIE
from apps.accounts.models import User
from apps.billing.models import Subscription, SubscriptionPlan
from apps.tenants.models import Tenant, TenantDomain, TenantMembership
from core.audit.models import AuditLog
from core.tenancy.context import tenant_context

from .factories import TenantFactory

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("trial_plan")]
SIGNUP = "/api/v1/auth/signup/"


def payload(**over):
    return {
        "email": "ram@himal.np",
        "password": "a-long-pass-123",
        "full_name": "Ram",
        "store_name": "Himal Store",
        "slug": "himal",
        **over,
    }


def test_signup_creates_user_store_domain_and_owner_membership(api, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        resp = api.post(SIGNUP, payload(slug="Himal"), format="json")
    assert resp.status_code == 201, resp.json()
    body = resp.json()
    assert body["tenant"]["slug"] == "himal" and body["tenant"]["status"] == "onboarding"
    assert body["access"] and REFRESH_COOKIE in resp.cookies

    tenant = Tenant.objects.get(slug="himal")
    user = User.objects.get(email="ram@himal.np")
    assert tenant.owner == user
    assert TenantDomain.objects.get(tenant=tenant).domain == "himal.localhost"
    with tenant_context(tenant):
        assert TenantMembership.objects.get().user == user
    assert AuditLog.objects.filter(action="tenant.created", tenant_id=tenant.pk).exists()
    with tenant_context(tenant):
        sub = Subscription.objects.get()
    assert (sub.status, sub.plan.code, sub.interval) == ("trialing", "trial", "monthly")
    assert sub.period_end - sub.period_start == timedelta(days=14) and sub.trial_ends_at == sub.period_end
    assert len(mail.outbox) == 1  # verification email


def test_signup_is_atomic_when_the_password_is_rejected(api):
    resp = api.post(SIGNUP, payload(password="short"), format="json")
    assert resp.status_code == 400 and "password" in resp.json()["error"]["details"]
    assert not Tenant.objects.exists() and not User.objects.exists()


def test_signup_is_atomic_when_the_email_exists(api):
    api.post(SIGNUP, payload(), format="json")
    resp = api.post(SIGNUP, payload(slug="other"), format="json")
    assert resp.status_code == 400 and "email" in resp.json()["error"]["details"]
    assert not Tenant.objects.filter(slug="other").exists()


@pytest.mark.parametrize(
    "slug",
    [
        "ab",
        "a" * 31,
        "-shop",
        "shop-",
        "my--shop",
        "my_shop",
        "shöp",
        "my shop",
        "www",
        "api",
        "admin",
        "merchant",
    ],
)
def test_invalid_or_reserved_slugs_are_rejected(api, slug):
    resp = api.post(SIGNUP, payload(slug=slug), format="json")
    assert resp.status_code == 400 and "slug" in resp.json()["error"]["details"]
    assert not User.objects.exists()


@pytest.mark.parametrize("slug", ["abc", "a" * 30, "nepal-tea-2", "123"])
def test_valid_slugs_are_accepted(api, slug):
    assert api.post(SIGNUP, payload(slug=slug), format="json").status_code == 201


def test_taken_slug_is_rejected(api):
    TenantFactory(slug="himal")
    resp = api.post(SIGNUP, payload(), format="json")
    assert resp.json()["error"]["details"]["slug"] == ["This name is already taken."]


def test_slug_availability_endpoint(api):
    TenantFactory(slug="taken")
    get = lambda slug: api.get("/api/v1/auth/slug-availability/", {"slug": slug}).json()  # noqa: E731
    assert get("Free-One") == {"slug": "free-one", "available": True, "reason": None}
    assert get("taken")["available"] is False
    assert get("www")["reason"] == "This name is reserved."


def test_my_stores_lists_only_active_memberships_across_tenants(api, store_a, store_b):
    from apps.tenants.tests.factories import MembershipFactory

    MembershipFactory(tenant=store_b.tenant, user=store_a.user)  # A's user also works at B
    MembershipFactory(tenant=TenantFactory(), user=store_a.user, status="removed")
    resp = api.get("/api/v1/auth/me/stores/", HTTP_AUTHORIZATION=f"Bearer {store_a.access}")
    assert {t["id"] for t in resp.json()} == {str(store_a.tenant.pk), str(store_b.tenant.pk)}


def test_signup_fails_cleanly_when_no_trial_plan_is_configured(api):
    SubscriptionPlan.objects.all().delete()
    resp = api.post(SIGNUP, payload(), format="json")
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "trial_plan_missing"
    assert not User.objects.exists() and not Tenant.objects.exists()
