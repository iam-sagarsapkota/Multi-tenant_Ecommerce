"""Step 6: RBAC (FR-RBAC-01 to 05), staff invitations, seat limits, last-owner rule."""

import re
from datetime import timedelta

import pytest
from django.core import mail
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone
from freezegun import freeze_time
from rest_framework.test import APIRequestFactory

from apps.accounts.services import issue_session
from apps.accounts.tests.factories import PASSWORD
from apps.billing.models import Subscription
from apps.tenants import staff
from apps.tenants.models import Role, Tenant, TenantMembership
from apps.tenants.tests.factories import MembershipFactory
from core.audit.models import AuditLog
from core.permissions import OWNER_ONLY, PERMISSIONS, SYSTEM_ROLES, HasPermission
from core.tenancy.context import tenant_context
from tests.rls import rls_enforced

pytestmark = pytest.mark.django_db
S = "/api/v1/merchant/staff"


@pytest.fixture(autouse=True)
def _emails_send_immediately(monkeypatch):
    """Invitation emails are queued on commit; the test transaction never commits."""
    monkeypatch.setattr("django.db.transaction.on_commit", lambda func, *args, **kwargs: func())


def _join(store, role_key=None, role=None):
    """A second member of `store` with a system or custom role, and their request headers."""
    m = MembershipFactory(tenant=store.tenant, role=role or Role.objects.get(key=role_key))
    access = issue_session(user=m.user).access
    return m, {"HTTP_AUTHORIZATION": f"Bearer {access}", "HTTP_X_TENANT_ID": str(store.tenant.pk)}


def _limits(store, **changes):
    plan = Subscription.all_tenants.get(tenant=store.tenant).plan
    plan.limits.update(changes)
    plan.save()


def _last_link_token() -> str:
    match = re.search(r"/invite\?token=(\S+)", mail.outbox[-1].body)
    assert match
    return match.group(1)


# --- FR-RBAC-01/02/05 -------------------------------------------------------------------------


def _views(patterns, prefix=""):
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _views(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), getattr(p.callback, "view_class", p.callback)


def test_every_merchant_view_declares_known_permissions():
    merchant = [
        (route, view)
        for route, view in _views(get_resolver().url_patterns)
        if route.startswith("api/v1/merchant/")
    ]
    assert merchant
    for route, view in merchant:
        declared = getattr(view, "required_permissions", None)
        assert declared is not None, f"{route} ({view.__name__}) must declare required_permissions"
        codes = [c for v in declared.values() for c in v] if isinstance(declared, dict) else declared
        assert set(codes) <= PERMISSIONS.keys(), route


def test_system_roles_use_known_codes_and_keep_owner_only_codes_for_owners():
    for key, codes in SYSTEM_ROLES.items():
        assert codes <= PERMISSIONS.keys()
        if key != "owner":
            assert not codes & OWNER_ONLY
    assert SYSTEM_ROLES["owner"] == frozenset(PERMISSIONS)
    assert "orders.refund" in SYSTEM_ROLES["manager"]  # confirmed with the product owner
    assert "customers.view" not in SYSTEM_ROLES["staff"]  # confirmed: only inside orders


def test_has_permission_fails_closed_when_a_merchant_view_forgets_to_declare(store_a):
    request = APIRequestFactory().get("/")
    request.membership = store_a.membership

    class Forgetful:
        pass

    assert HasPermission().has_permission(request, Forgetful()) is False

    class ReadOnly:
        required_permissions = {"GET": ()}

    assert HasPermission().has_permission(request, ReadOnly()) is True
    head = APIRequestFactory().head("/")
    head.membership = store_a.membership
    assert HasPermission().has_permission(head, ReadOnly()) is True
    post = APIRequestFactory().post("/")
    post.membership = store_a.membership
    assert HasPermission().has_permission(post, ReadOnly()) is False  # unlisted method: refused
    request.membership = None  # non-merchant surfaces are not checked here
    assert HasPermission().has_permission(request, Forgetful()) is True


def test_staff_is_blocked_from_billing_settings_and_staff_management(api, store_a):
    _, headers = _join(store_a, "staff")
    for url in ["/api/v1/merchant/billing/subscription/", "/api/v1/merchant/billing/invoices/"]:
        resp = api.get(url, **headers)
        assert resp.status_code == 403 and resp.json()["error"]["code"] == "permission_denied", url
    assert api.get("/api/v1/merchant/onboarding/", **headers).status_code == 403
    assert api.get(f"{S}/members/", **headers).status_code == 403
    me = api.get("/api/v1/merchant/tenant/", **headers).json()
    assert me["role"] == "Staff" and me["permissions"] == sorted(SYSTEM_ROLES["staff"])


def test_manager_cannot_reach_owner_only_areas(api, store_a):
    _, headers = _join(store_a, "manager")
    assert api.get("/api/v1/merchant/billing/plans/", **headers).status_code == 403
    assert api.post(f"{S}/invitations/", {}, format="json", **headers).status_code == 403


def test_owner_sees_everything(api, store_a):
    me = api.get("/api/v1/merchant/tenant/", **store_a.headers()).json()
    assert me["role"] == "Owner" and set(me["permissions"]) == PERMISSIONS.keys()
    assert api.get("/api/v1/merchant/billing/subscription/", **store_a.headers()).status_code == 200
    roles = api.get(f"{S}/roles/", **store_a.headers()).json()
    assert [r["key"] for r in roles] == ["owner", "manager", "staff"]
    codes = api.get(f"{S}/permissions/", **store_a.headers()).json()
    assert {c["code"] for c in codes if c["owner_only"]} == OWNER_ONLY


# --- FR-RBAC-03 custom roles ------------------------------------------------------------------


def test_custom_role_grants_exactly_its_codes(api, store_a):
    body = {"name": "Packer", "permissions": ["orders.view", "customers.view"]}
    role = api.post(f"{S}/roles/", body, format="json", **store_a.headers())
    assert role.status_code == 201 and role.json()["is_system"] is False
    _, headers = _join(store_a, role=Role.objects.get(pk=role.json()["id"]))
    me = api.get("/api/v1/merchant/tenant/", **headers).json()
    assert me["role"] == "Packer" and me["permissions"] == ["customers.view", "orders.view"]
    assert api.get("/api/v1/merchant/onboarding/", **headers).status_code == 403

    body = {"name": "Packer", "permissions": ["orders.view"]}
    updated = api.put(f"{S}/roles/{role.json()['id']}/", body, format="json", **store_a.headers())
    assert updated.json()["permissions"] == ["orders.view"]
    assert AuditLog.objects.filter(action__in=["role.created", "role.updated"]).count() == 2


@pytest.mark.parametrize(
    ("codes", "message"),
    [(["orders.view", "bananas.eat"], "Unknown permission"), (["staff.manage"], "Only owners")],
)
def test_custom_role_rejects_unknown_and_owner_only_codes(api, store_a, codes, message):
    resp = api.post(f"{S}/roles/", {"name": "X", "permissions": codes}, format="json", **store_a.headers())
    assert resp.status_code == 400 and message in str(resp.json()["error"]["details"])


def test_custom_role_names_are_unique_including_system_names(api, store_a):
    resp = api.post(
        f"{S}/roles/", {"name": "manager", "permissions": ["orders.view"]}, format="json", **store_a.headers()
    )
    assert resp.status_code == 400


def test_custom_roles_need_a_plan_that_allows_them(api, store_a):
    _limits(store_a, custom_roles=False)
    body = {"name": "Packer", "permissions": ["orders.view"]}
    resp = api.post(f"{S}/roles/", body, format="json", **store_a.headers())
    assert resp.status_code == 402 and resp.json()["error"]["details"] == {"feature": "custom_roles"}


def test_role_in_use_cannot_be_deleted_system_roles_cannot_be_edited(api, store_a):
    with tenant_context(store_a.tenant):
        role = staff.create_role(
            tenant=store_a.tenant, actor=store_a.user, name="Packer", permissions=["orders.view"]
        )
    m, _ = _join(store_a, role=role)
    assert api.delete(f"{S}/roles/{role.pk}/", **store_a.headers()).status_code == 409
    system = Role.objects.get(key="staff").pk
    assert api.delete(f"{S}/roles/{system}/", **store_a.headers()).status_code == 404
    # once nobody active uses it, it goes; removed members fall back to the system Staff role
    assert api.delete(f"{S}/members/{m.pk}/", **store_a.headers()).status_code == 204
    assert api.delete(f"{S}/roles/{role.pk}/", **store_a.headers()).status_code == 204
    assert TenantMembership.all_tenants.get(pk=m.pk).role.key == "staff"


def test_roles_are_row_level_isolated(store_a, store_b):
    with tenant_context(store_a.tenant):
        staff.create_role(
            tenant=store_a.tenant, actor=store_a.user, name="A only", permissions=["orders.view"]
        )
    with rls_enforced() as cursor, tenant_context(store_b.tenant):
        cursor.execute("SELECT name FROM roles")
        assert {r[0] for r in cursor.fetchall()} == {"Owner", "Manager", "Staff"}
        cursor.execute(
            "UPDATE roles SET name = 'hacked' WHERE tenant_id IS NULL OR tenant_id = %s", [store_a.tenant.pk]
        )
        assert cursor.rowcount == 0  # system roles are read-only, A's are invisible


# --- FR-RBAC-04 invitations -------------------------------------------------------------------


def test_invite_new_person_who_creates_an_account(api, store_a):
    role = Role.objects.get(key="manager").pk
    resp = api.post(
        f"{S}/invitations/",
        {"email": "New@Shop.np", "role_id": str(role)},
        format="json",
        **store_a.headers(),
    )
    assert resp.status_code == 201 and resp.json()["status"] == "invited"
    assert mail.outbox[-1].to == ["new@shop.np"] and "72 hours" in mail.outbox[-1].body
    token = _last_link_token()

    preview = api.post("/api/v1/auth/invitations/preview/", {"token": token}, format="json").json()
    assert preview == {
        "store_name": store_a.tenant.name,
        "role": "Manager",
        "email": "new@shop.np",
        "has_account": False,
    }

    weak = api.post(
        "/api/v1/auth/invitations/accept/",
        {"token": token, "full_name": "N", "password": "123"},
        format="json",
    )
    assert weak.status_code == 400
    nameless = api.post(
        "/api/v1/auth/invitations/accept/", {"token": token, "password": PASSWORD}, format="json"
    )
    assert nameless.status_code == 400 and "full_name" in nameless.json()["error"]["details"]
    body = {"token": token, "full_name": "New Person", "password": PASSWORD}
    accepted = api.post("/api/v1/auth/invitations/accept/", body, format="json")
    assert accepted.status_code == 200 and accepted.json()["access"] and "refresh_token" in accepted.cookies
    assert accepted.json()["tenant"]["id"] == str(store_a.tenant.pk)
    assert accepted.json()["user"]["email_verified"] is True

    headers = {
        "HTTP_AUTHORIZATION": f"Bearer {accepted.json()['access']}",
        "HTTP_X_TENANT_ID": str(store_a.tenant.pk),
    }
    assert api.get("/api/v1/merchant/tenant/", **headers).json()["role"] == "Manager"
    # one use only
    again = api.post("/api/v1/auth/invitations/accept/", body, format="json")
    assert again.status_code == 400 and again.json()["error"]["code"] == "invite_invalid"
    assert AuditLog.objects.filter(action__in=["member.invited", "member.joined"]).count() == 2


def test_invite_existing_account_must_log_in_as_that_email(api, store_a, store_b):
    invitee = store_b.user  # already has an account (owner of store B)
    role = Role.objects.get(key="staff").pk
    api.post(
        f"{S}/invitations/",
        {"email": invitee.email, "role_id": str(role)},
        format="json",
        **store_a.headers(),
    )
    token = _last_link_token()
    assert api.post("/api/v1/auth/invitations/preview/", {"token": token}, format="json").json()[
        "has_account"
    ]

    anonymous = api.post("/api/v1/auth/invitations/accept/", {"token": token}, format="json")
    assert anonymous.status_code == 401 and anonymous.json()["error"]["code"] == "login_required"
    wrong = api.post(
        "/api/v1/auth/invitations/accept/",
        {"token": token},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {store_a.access}",
    )
    assert wrong.status_code == 401
    ok = api.post(
        "/api/v1/auth/invitations/accept/",
        {"token": token},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {store_b.access}",
    )
    assert ok.status_code == 200 and "access" not in ok.json()
    stores = api.get("/api/v1/auth/me/stores/", HTTP_AUTHORIZATION=f"Bearer {store_b.access}").json()
    assert {s["id"] for s in stores} == {str(store_a.tenant.pk), str(store_b.tenant.pk)}


def test_invite_link_expires_after_72_hours_and_resend_replaces_it(api, store_a):
    role = Role.objects.get(key="staff").pk
    invite = {"email": "late@shop.np", "role_id": str(role)}
    api.post(f"{S}/invitations/", invite, format="json", **store_a.headers())
    first = _last_link_token()
    with freeze_time(timezone.now() + timedelta(hours=72, minutes=1)):
        resp = api.post("/api/v1/auth/invitations/preview/", {"token": first}, format="json")
        assert resp.json()["error"]["code"] == "invite_invalid"
    api.post(f"{S}/invitations/", invite, format="json", **store_a.headers())  # re-send
    second = _last_link_token()
    assert api.post("/api/v1/auth/invitations/preview/", {"token": first}, format="json").status_code == 400
    assert api.post("/api/v1/auth/invitations/preview/", {"token": second}, format="json").status_code == 200
    assert api.post("/api/v1/auth/invitations/preview/", {"token": "junk"}, format="json").status_code == 400


def test_cannot_invite_an_active_member(api, store_a):
    body = {"email": store_a.user.email, "role_id": str(Role.objects.get(key="staff").pk)}
    resp = api.post(f"{S}/invitations/", body, format="json", **store_a.headers())
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "already_member"


def test_seat_limit_counts_staff_and_pending_invites_but_not_owners(api, store_a):
    _limits(store_a, staff=1)
    staff_role, owner = str(Role.objects.get(key="staff").pk), str(Role.objects.get(key="owner").pk)

    def invite(email, role):  # fresh token each call: the last one runs 73 h in the future
        headers = {
            **store_a.headers(),
            "HTTP_AUTHORIZATION": f"Bearer {issue_session(user=store_a.user).access}",
        }
        return api.post(f"{S}/invitations/", {"email": email, "role_id": role}, format="json", **headers)

    assert invite("one@shop.np", staff_role).status_code == 201
    assert invite("one@shop.np", staff_role).status_code == 201  # re-send keeps its own seat
    full = invite("two@shop.np", staff_role)
    assert full.status_code == 402 and full.json()["error"]["details"] == {
        "resource": "staff",
        "limit": 1,
        "current": 1,
    }
    assert invite("co-owner@shop.np", owner).status_code == 201  # owners don't use a seat
    usage = api.get("/api/v1/merchant/billing/subscription/", **store_a.headers()).json()["usage"]
    assert {"resource": "staff", "current": 1, "limit": 1} in usage
    with freeze_time(timezone.now() + timedelta(hours=73)):  # an expired invite frees its seat
        assert invite("two@shop.np", staff_role).status_code == 201


# --- FR-RBAC-02 owners, role changes, removal -------------------------------------------------


def test_last_owner_cannot_be_demoted_or_removed(api, store_a):
    me = store_a.membership.pk
    staff_role = str(Role.objects.get(key="staff").pk)
    demote = api.patch(f"{S}/members/{me}/", {"role_id": staff_role}, format="json", **store_a.headers())
    assert demote.status_code == 409 and demote.json()["error"]["code"] == "last_owner"
    assert api.delete(f"{S}/members/{me}/", **store_a.headers()).status_code == 409


def test_with_two_owners_one_can_step_down_and_account_ownership_moves(api, store_a):
    Tenant.objects.filter(pk=store_a.tenant.pk).update(owner=store_a.user)
    second, second_headers = _join(store_a, "owner")
    staff_role = str(Role.objects.get(key="staff").pk)
    resp = api.patch(
        f"{S}/members/{store_a.membership.pk}/", {"role_id": staff_role}, format="json", **second_headers
    )
    assert resp.status_code == 200 and resp.json()["role"]["name"] == "Staff"
    assert Tenant.objects.get(pk=store_a.tenant.pk).owner == second.user  # billing emails follow
    assert api.get("/api/v1/merchant/billing/plans/", **store_a.headers()).status_code == 403
    entry = AuditLog.objects.get(action="member.role_changed")
    assert entry.changes == {"role": ["Owner", "Staff"]}


def test_demoting_an_owner_needs_a_free_seat(api, store_a):
    _limits(store_a, staff=0)
    second, _ = _join(store_a, "owner")
    staff_role = str(Role.objects.get(key="staff").pk)
    resp = api.patch(f"{S}/members/{second.pk}/", {"role_id": staff_role}, format="json", **store_a.headers())
    assert resp.status_code == 402
    assert TenantMembership.all_tenants.get(pk=second.pk).role.key == "owner"


def test_removed_member_loses_access_on_their_next_request(api, store_a):
    m, headers = _join(store_a, "staff")
    assert api.get("/api/v1/merchant/tenant/", **headers).status_code == 200
    assert api.delete(f"{S}/members/{m.pk}/", **store_a.headers()).status_code == 204
    assert api.get("/api/v1/merchant/tenant/", **headers).status_code == 403
    assert AuditLog.objects.filter(action="member.removed").exists()


def test_revoking_an_invite_kills_the_link(api, store_a):
    role = str(Role.objects.get(key="staff").pk)
    m = api.post(
        f"{S}/invitations/", {"email": "nope@shop.np", "role_id": role}, format="json", **store_a.headers()
    )
    token = _last_link_token()
    listed = api.get(f"{S}/members/", **store_a.headers()).json()
    assert [x["email"] for x in listed] == [store_a.user.email, "nope@shop.np"]
    assert api.delete(f"{S}/members/{m.json()['id']}/", **store_a.headers()).status_code == 204
    assert api.post("/api/v1/auth/invitations/preview/", {"token": token}, format="json").status_code == 400
    assert not TenantMembership.all_tenants.filter(pk=m.json()["id"]).exists()


def test_member_of_another_store_cannot_be_touched(api, store_a, store_b):
    staff_role = str(Role.objects.get(key="staff").pk)
    resp = api.patch(
        f"{S}/members/{store_b.membership.pk}/", {"role_id": staff_role}, format="json", **store_a.headers()
    )
    assert resp.status_code == 404


def test_signup_owner_gets_the_owner_role(api, trial_plan):
    body = {"email": "o@shop.np", "password": PASSWORD, "full_name": "O", "store_name": "O", "slug": "ostore"}
    tenant_id = api.post("/api/v1/auth/signup/", body, format="json").json()["tenant"]["id"]
    assert TenantMembership.all_tenants.get(tenant_id=tenant_id).role.key == "owner"
