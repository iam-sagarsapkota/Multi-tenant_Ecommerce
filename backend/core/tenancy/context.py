"""The current tenant, held in a contextvar and mirrored into the DB session for RLS."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING

from django.db import connection, transaction

if TYPE_CHECKING:
    from apps.tenants.models import Tenant

_current: ContextVar[Tenant | None] = ContextVar("current_tenant", default=None)


class TenantContextMissing(RuntimeError):
    """Tenant-owned data was touched with no tenant set: a bug, never a user error."""


def get_current_tenant() -> Tenant:
    tenant = _current.get()
    if tenant is None:
        raise TenantContextMissing("No tenant in context; wrap the code in tenant_context(tenant).")
    return tenant


def get_current_tenant_or_none() -> Tenant | None:
    return _current.get()


def _set_db_tenant(tenant: Tenant | None) -> None:
    # set_config(..., true) == SET LOCAL: scoped to the transaction, safe with PgBouncer.
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('app.tenant_id', %s, true)", [str(tenant.pk) if tenant else ""])


@contextmanager
def tenant_context(tenant: Tenant) -> Iterator[Tenant]:
    """Run a block as `tenant`: ORM managers filter by it and Postgres RLS enforces it.

    Opens a transaction (or savepoint) because SET LOCAL only lives inside one. On normal
    exit the outer tenant is restored, since releasing a savepoint keeps SET LOCAL; on an
    exception the rollback undoes it.
    """
    previous = _current.get()
    token = _current.set(tenant)
    try:
        with transaction.atomic():
            _set_db_tenant(tenant)
            yield tenant
            _set_db_tenant(previous)
    finally:
        _current.reset(token)
