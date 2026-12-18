from celery import shared_task

from core.tenancy.context import get_current_tenant
from core.tenancy.tasks import TenantTask

from . import csv_io, images
from .models import CatalogJob, ProductImage


@shared_task(base=TenantTask, autoretry_for=(ConnectionError,), retry_backoff=True, max_retries=5)
def process_product_image(*, tenant_id: str, image_id: str) -> None:
    image = ProductImage.objects.filter(pk=image_id).first()
    if image is not None:  # deleted before the worker got to it
        images.process(image)


@shared_task(base=TenantTask)
def run_catalog_job(*, tenant_id: str, job_id: str) -> None:
    csv_io.run_job(tenant=get_current_tenant(), job=CatalogJob.objects.get(pk=job_id))
