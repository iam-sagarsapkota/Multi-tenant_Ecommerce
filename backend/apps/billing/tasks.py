from celery import shared_task

from apps.tenants.models import Tenant
from core.tenancy.context import get_current_tenant
from core.tenancy.tasks import TenantTask

from . import services


@shared_task
def run_billing() -> int:
    """Beat entry point: fan out one tick per store (tenants is a global table, no RLS)."""
    ids = list(Tenant.objects.exclude(status=Tenant.Status.CLOSED).values_list("pk", flat=True))
    for tenant_id in ids:
        billing_tick.delay(tenant_id=str(tenant_id))
    return len(ids)


@shared_task(base=TenantTask, autoretry_for=(Exception,), retry_backoff=True, max_retries=5)
def billing_tick(*, tenant_id: str) -> None:
    services.billing_tick(tenant=get_current_tenant())
