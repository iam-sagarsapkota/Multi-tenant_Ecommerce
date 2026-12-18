"""FR-TEN-03: onboarding wizard, progress saved per step, publish."""

import pytest
from django.utils import timezone

from apps.tenants.models import Tenant
from apps.tenants.services import ONBOARDING_STEPS, mark_step_done
from core.audit.models import AuditLog

pytestmark = pytest.mark.django_db
M = "/api/v1/merchant/onboarding"


@pytest.fixture
def onboarding_store(store_a):
    Tenant.objects.filter(pk=store_a.tenant.pk).update(status="onboarding")
    store_a.tenant.refresh_from_db()
    return store_a


DETAILS = {
    "name": "Himal Tea",
    "contact_email": "Hello@Himal.np",
    "contact_phone": "+977-9812345678",
    "pan_vat_no": "123456789",
    "address": "Thamel, Kathmandu",
}


def test_new_store_sees_full_checklist(api, onboarding_store):
    body = api.get(f"{M}/", **onboarding_store.headers()).json()
    assert [s["key"] for s in body["steps"]] == list(ONBOARDING_STEPS)
    assert not any(s["done"] for s in body["steps"])
    assert body["can_publish"] is False
    assert body["blockers"] == [*ONBOARDING_STEPS, "email_verification"]


def test_store_details_step_saves_normalises_and_audits(api, onboarding_store):
    resp = api.put(f"{M}/store-details/", DETAILS, format="json", **onboarding_store.headers())
    assert resp.status_code == 200, resp.json()
    assert resp.json()["contact_phone"] == "+9779812345678"
    assert resp.json()["contact_email"] == "hello@himal.np"

    state = api.get(f"{M}/", **onboarding_store.headers()).json()
    assert state["steps"][0] == {
        "key": "store_details",
        "done": True,
        "done_at": state["steps"][0]["done_at"],
    }
    assert state["steps"][0]["done_at"]
    assert api.get(f"{M}/store-details/", **onboarding_store.headers()).json()["name"] == "Himal Tea"

    entry = AuditLog.objects.get(action="settings.store_details")
    assert entry.changes["name"][1] == "Himal Tea" and entry.tenant_id == onboarding_store.tenant.pk


@pytest.mark.parametrize(
    ("field", "value"), [("contact_phone", "12345"), ("pan_vat_no", "12AB"), ("contact_email", "x")]
)
def test_store_details_validation(api, onboarding_store, field, value):
    resp = api.put(
        f"{M}/store-details/", {**DETAILS, field: value}, format="json", **onboarding_store.headers()
    )
    assert resp.status_code == 400 and field in resp.json()["error"]["details"]


def test_mark_step_done_is_idempotent_and_rejects_unknown_steps(onboarding_store):
    tenant = onboarding_store.tenant
    mark_step_done(tenant=tenant, step="shipping")
    first = tenant.settings["onboarding"]["shipping"]
    mark_step_done(tenant=tenant, step="shipping")
    assert tenant.settings["onboarding"]["shipping"] == first
    with pytest.raises(ValueError):
        mark_step_done(tenant=tenant, step="nope")


def test_publish_is_blocked_until_checklist_and_email_are_done(api, onboarding_store):
    resp = api.post(f"{M}/publish/", **onboarding_store.headers())
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "onboarding_incomplete"

    for step in ONBOARDING_STEPS:
        mark_step_done(tenant=onboarding_store.tenant, step=step)
    resp = api.post(f"{M}/publish/", **onboarding_store.headers())
    assert resp.json()["error"]["details"]["blockers"] == ["email_verification"]

    owner = onboarding_store.tenant.owner  # FR-AUTH-02: the owner's email gates going live
    owner.email_verified_at = timezone.now()
    owner.save()
    assert api.get(f"{M}/", **onboarding_store.headers()).json()["can_publish"] is True
    resp = api.post(f"{M}/publish/", **onboarding_store.headers())
    assert resp.status_code == 200 and resp.json()["status"] == "active"
    assert AuditLog.objects.filter(action="tenant.published").exists()

    again = api.post(f"{M}/publish/", **onboarding_store.headers())
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_published"


def test_storefront_info_is_resolved_from_host(api, onboarding_store):
    from apps.tenants.tests.factories import TenantDomainFactory

    TenantDomainFactory(tenant=onboarding_store.tenant, domain="himal.localhost")
    body = api.get("/api/v1/store/info/", HTTP_HOST="himal.localhost").json()
    assert body == {
        "name": onboarding_store.tenant.name,
        "slug": onboarding_store.tenant.slug,
        "is_open": False,
    }
