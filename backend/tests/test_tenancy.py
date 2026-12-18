"""Step 3 definition of done: no tenant context raises, the ORM scopes by tenant, RLS blocks raw SQL."""

import pytest
from celery import shared_task
from django.apps import apps
from django.db import connection, transaction
from django.utils import timezone

from apps.tenants.models import TenantDomain, TenantMembership
from apps.tenants.tests.factories import MembershipFactory, TenantDomainFactory, TenantFactory
from core.tenancy.context import TenantContextMissing, get_current_tenant_or_none, tenant_context
from core.tenancy.models import TenantOwnedModel
from core.tenancy.resolver import tenant_id_for_host
from core.tenancy.tasks import TenantTask

from .rls import rls_enforced

pytestmark = pytest.mark.django_db


def test_querying_tenant_data_without_context_raises():
    MembershipFactory()
    with pytest.raises(TenantContextMissing):
        list(TenantMembership.objects.all())


def test_manager_scopes_to_current_tenant_and_nested_contexts_restore(store_a, store_b):
    with tenant_context(store_a.tenant):
        assert list(TenantMembership.objects.all()) == [store_a.membership]
        with tenant_context(store_b.tenant):
            assert list(TenantMembership.objects.all()) == [store_b.membership]
        assert list(TenantMembership.objects.all()) == [store_a.membership]
        assert get_current_tenant_or_none() == store_a.tenant
    assert get_current_tenant_or_none() is None


def test_save_takes_tenant_from_context_and_refuses_other_tenants(store_a, store_b):
    with tenant_context(store_a.tenant):
        m = TenantMembership(user=store_b.user, role=store_a.membership.role, status="active")
        m.save()
        assert m.tenant == store_a.tenant
        with pytest.raises(PermissionError):
            TenantMembership(tenant=store_b.tenant, user=store_a.user, role=store_a.membership.role).save()


def _visible_tenants(cursor) -> set[str]:
    cursor.execute("SELECT tenant_id::text FROM tenant_memberships")
    return {row[0] for row in cursor.fetchall()}


def test_rls_blocks_raw_queries_for_other_tenants(store_a, store_b):
    with rls_enforced() as cursor:
        assert _visible_tenants(cursor) == set()  # no tenant set: nothing visible
        with tenant_context(store_a.tenant):
            assert _visible_tenants(cursor) == {str(store_a.tenant.pk)}
            cursor.execute(
                "UPDATE tenant_memberships SET status = 'removed' WHERE tenant_id = %s", [store_b.tenant.pk]
            )
            assert cursor.rowcount == 0  # B's rows are invisible to UPDATE too
        with tenant_context(store_b.tenant):
            assert _visible_tenants(cursor) == {str(store_b.tenant.pk)}


def test_rls_rejects_inserting_rows_for_another_tenant(store_a, store_b):
    with (
        rls_enforced() as cursor,
        tenant_context(store_a.tenant),
        pytest.raises(Exception, match="row-level security"),
        transaction.atomic(),
    ):
        cursor.execute(
            "INSERT INTO tenant_memberships (id, tenant_id, user_id, status, created_at, updated_at) "
            "VALUES (gen_random_uuid(), %s, %s, 'active', now(), now())",
            [store_b.tenant.pk, store_a.user.pk],
        )


def test_every_tenant_owned_table_has_forced_rls_and_a_policy():
    tables = [
        m._meta.db_table for m in apps.get_models() if issubclass(m, TenantOwnedModel) and not m._meta.proxy
    ]
    assert tables, "expected at least one tenant-owned model"
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT c.relname FROM pg_class c WHERE c.relname = ANY(%s) "
            "AND c.relrowsecurity AND c.relforcerowsecurity "
            "AND EXISTS (SELECT 1 FROM pg_policies p WHERE p.tablename = c.relname)",
            [tables],
        )
        protected = {row[0] for row in cursor.fetchall()}
    assert set(tables) - protected == set(), "add enable_rls(<table>) to the model's migration"


@shared_task(base=TenantTask)
def count_memberships(*, tenant_id: str) -> int:
    return TenantMembership.objects.count()


def test_tenant_task_runs_inside_its_tenant_context(store_a, store_b):
    MembershipFactory(tenant=store_a.tenant)
    assert count_memberships.delay(tenant_id=str(store_a.tenant.pk)).get() == 2
    assert count_memberships.delay(tenant_id=str(store_b.tenant.pk)).get() == 1
    assert get_current_tenant_or_none() is None


def test_host_resolves_only_verified_domains_and_cache_is_invalidated():
    domain = TenantDomainFactory(domain="Shop.Localhost")
    assert tenant_id_for_host("shop.localhost:80") == str(domain.tenant_id)
    assert tenant_id_for_host("unknown.localhost") is None
    TenantDomain.objects.filter(pk=domain.pk).update(verified_at=None)
    TenantDomain.objects.get(pk=domain.pk).save()  # save() drops the cached lookup
    assert tenant_id_for_host("shop.localhost") is None
    TenantFactory()  # unrelated tenant changes nothing
    assert tenant_id_for_host("shop.localhost") is None


# --- middleware ---------------------------------------------------------------------------

URL = "/api/v1/merchant/tenant/"


def test_merchant_api_requires_tenant_header(api, store_a):
    resp = api.get(URL, HTTP_AUTHORIZATION=f"Bearer {store_a.access}")
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "tenant_required"


def test_merchant_api_requires_authentication(api, store_a):
    assert api.get(URL, HTTP_X_TENANT_ID=str(store_a.tenant.pk)).status_code == 401
    resp = api.get(URL, HTTP_X_TENANT_ID=str(store_a.tenant.pk), HTTP_AUTHORIZATION="Bearer junk")
    assert resp.status_code == 401


def test_member_reaches_their_store(api, store_a):
    resp = api.get(URL, **store_a.headers())
    assert resp.status_code == 200 and resp.json()["id"] == str(store_a.tenant.pk)


@pytest.mark.parametrize("status", ["invited", "removed"])
def test_inactive_membership_is_forbidden(api, store_a, status):
    TenantMembership.all_tenants.filter(pk=store_a.membership.pk).update(
        status=status, invited_at=timezone.now()
    )
    resp = api.get(URL, **store_a.headers())
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "tenant_forbidden"


def test_unknown_tenant_is_forbidden(api, store_a):
    resp = api.get(
        URL,
        HTTP_AUTHORIZATION=f"Bearer {store_a.access}",
        HTTP_X_TENANT_ID="01900000-0000-7000-8000-000000000000",
    )
    assert resp.status_code == 403


def test_store_api_unknown_host_is_404(api):
    resp = api.get("/api/v1/store/anything/", HTTP_HOST="nope.localhost")
    assert resp.status_code == 404 and resp.json()["error"]["code"] == "store_not_found"


def test_membership_self_read_policy_only_exposes_the_users_own_rows(store_a, store_b):
    from apps.tenants.selectors import stores_for_user

    MembershipFactory(tenant=store_b.tenant, user=store_a.user)
    with rls_enforced() as cursor:
        assert {t.pk for t in stores_for_user(user=store_a.user)} == {store_a.tenant.pk, store_b.tenant.pk}
        assert {t.pk for t in stores_for_user(user=store_b.user)} == {store_b.tenant.pk}
        # The selector clears app.user_id again: nothing is readable without a tenant afterwards.
        assert _visible_tenants(cursor) == set()
