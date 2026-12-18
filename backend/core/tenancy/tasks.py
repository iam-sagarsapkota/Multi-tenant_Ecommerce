from typing import Any

from celery import Task

from .context import tenant_context


class TenantTask(Task):
    """Celery base for tenant work: `@shared_task(base=TenantTask)` + a `tenant_id` kwarg.

    Tasks get only the id (never a model) and re-enter the tenant context before running.
    """

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        from apps.tenants.models import Tenant

        tenant = Tenant.objects.get(pk=kwargs["tenant_id"])
        with tenant_context(tenant):
            return super().__call__(*args, **kwargs)
