from typing import Any

from django.db import models

from .context import get_current_tenant, get_current_tenant_or_none


class TenantManager(models.Manager[Any]):
    """Default manager: always filtered to the current tenant; raises when none is set."""

    def get_queryset(self) -> models.QuerySet[Any]:
        return super().get_queryset().filter(tenant=get_current_tenant())


class TenantOwnedModel(models.Model):
    """Base for every tenant-owned table. Remember `enable_rls()` in its migration;
    tests/test_tenancy.py fails if a subclass table has no RLS policy."""

    tenant = models.ForeignKey("tenants.Tenant", on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = TenantManager()
    # Unfiltered access for platform jobs; RLS still applies unless the DB role bypasses it.
    all_tenants = models.Manager()  # noqa: DJ012 (ruff reads models.Manager() as a field)

    class Meta:
        abstract = True

    def save(self, *args: Any, **kwargs: Any) -> None:
        current = get_current_tenant_or_none()
        if self.tenant_id is None:
            self.tenant = get_current_tenant()
        elif current is not None and self.tenant_id != current.pk:
            raise PermissionError("Refusing to save a row for another tenant.")
        super().save(*args, **kwargs)
