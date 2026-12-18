import pytest
from django.db import connection, transaction

from apps.accounts.tests.factories import PASSWORD, UserFactory
from core.audit.models import AuditLog
from core.audit.services import record
from core.tenancy.context import tenant_context

from .rls import rls_enforced

pytestmark = pytest.mark.django_db


def test_audit_rows_are_append_only():
    entry = record(action="test.thing")
    for sql in ("UPDATE audit_logs SET action = 'x' WHERE id = %s", "DELETE FROM audit_logs WHERE id = %s"):
        with pytest.raises(Exception, match="append-only"), transaction.atomic():
            connection.cursor().execute(sql, [entry.pk])


def test_record_captures_tenant_actor_and_target(store_a):
    with tenant_context(store_a.tenant):
        entry = record(
            action="settings.update",
            actor=store_a.user,
            target=store_a.tenant,
            changes={"name": ["Old", "New"]},
            ip="10.1.1.1",
            user_agent="ua",
        )
    assert entry.tenant_id == store_a.tenant.pk
    assert (entry.actor_type, entry.actor_id) == ("user", store_a.user.pk)
    assert (entry.target_type, entry.target_id) == ("tenants.tenant", str(store_a.tenant.pk))


def test_tenants_read_only_their_own_audit_rows(store_a, store_b):
    record(action="platform.thing")
    for ctx in (store_a, store_b):
        with tenant_context(ctx.tenant):
            record(action="store.thing", actor=ctx.user)
    with rls_enforced() as cursor, tenant_context(store_a.tenant):
        cursor.execute("SELECT tenant_id FROM audit_logs")
        assert [r[0] for r in cursor.fetchall()] == [store_a.tenant.pk]


def test_login_success_failure_and_logout_are_audited(api):
    user = UserFactory()
    api.post("/api/v1/auth/login/", {"email": user.email, "password": "bad-password-x"}, format="json")
    api.post(
        "/api/v1/auth/login/",
        {"email": user.email, "password": PASSWORD},
        format="json",
        HTTP_USER_AGENT="pytest",
    )
    api.post("/api/v1/auth/logout/")
    actions = list(AuditLog.objects.order_by("created_at").values_list("action", "actor_id", "user_agent"))
    assert actions == [
        ("auth.login_failed", None, ""),
        ("auth.login", user.pk, "pytest"),
        ("auth.logout", user.pk, ""),
    ]
