import math

from django.db.models import Prefetch, QuerySet, Sum

from apps.tenants.models import Tenant

from .models import CatalogJob, Category, Product, ProductImage, ProductVariant

MB = 1024 * 1024


def count_products(tenant: Tenant) -> int:
    """Plan `products` usage (confirmed rule): drafts and active products; archived ones are free."""
    return Product.objects.filter(tenant=tenant).exclude(status=Product.Status.ARCHIVED).count()


def storage_mb(tenant: Tenant) -> int:
    """Plan `storage_mb` usage: product images (original + resized), rounded up."""
    used = ProductImage.objects.filter(tenant=tenant).aggregate(total=Sum("bytes"))["total"] or 0
    return math.ceil(used / MB)


def categories(tenant: Tenant) -> QuerySet[Category]:
    return Category.objects.filter(tenant=tenant).order_by("position", "created_at")


def products(tenant: Tenant) -> QuerySet[Product]:
    """List and detail: variants and images in two extra queries, not one per product."""
    return Product.objects.filter(tenant=tenant).prefetch_related(
        Prefetch(
            "variants", queryset=ProductVariant.objects.order_by("-is_default", "position", "created_at")
        ),
        Prefetch("images", queryset=ProductImage.objects.order_by("position", "created_at")),
    )


def jobs(tenant: Tenant) -> QuerySet[CatalogJob]:
    return CatalogJob.objects.filter(tenant=tenant)
