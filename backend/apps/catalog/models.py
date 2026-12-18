"""Catalog (PRD §7.1, FR-CAT-01 to 05). Prices are integer paisa."""

import uuid

from django.db import models
from django.db.models import Q

from core.tenancy.models import TenantOwnedModel

MAX_CATEGORY_DEPTH = 3  # FR-CAT-01
MAX_OPTION_TYPES = 3  # FR-CAT-03
MAX_VARIANTS = 100  # confirmed with the product owner
MAX_IMAGES = 10  # FR-CAT-04


class Category(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    parent = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="children"
    )
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140)
    position = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        db_table = "categories"
        constraints = [models.UniqueConstraint(fields=["tenant", "slug"], name="uniq_category_slug")]
        indexes = [models.Index(fields=["tenant", "parent", "position"], name="category_tree")]

    def __str__(self) -> str:
        return self.name


class Product(TenantOwnedModel):
    class Status(models.TextChoices):
        DRAFT = "draft"
        ACTIVE = "active"
        ARCHIVED = "archived"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    category = models.ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    name = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220)
    description = models.TextField(blank=True, help_text="Sanitised HTML.")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
    is_taxable = models.BooleanField(default=True)
    seo = models.JSONField(default=dict, blank=True, help_text='{"title": "", "description": ""}')
    # [{"name": "Size", "values": ["S", "M"]}, ...]; up to 3 option types (FR-CAT-03).
    options = models.JSONField(default=list, blank=True)
    version = models.PositiveIntegerField(default=1, help_text="Optimistic concurrency (PRD §9).")

    class Meta:
        db_table = "products"
        constraints = [models.UniqueConstraint(fields=["tenant", "slug"], name="uniq_product_slug")]
        indexes = [models.Index(fields=["tenant", "status", "-created_at"], name="product_list")]

    def __str__(self) -> str:
        return self.name


class ProductVariant(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="variants")
    sku = models.CharField(max_length=64)
    options = models.JSONField(default=dict, blank=True, help_text='{"Size": "M", "Color": "Red"}')
    price = models.BigIntegerField()
    compare_at_price = models.BigIntegerField(null=True, blank=True)
    cost = models.BigIntegerField(null=True, blank=True)
    weight_g = models.PositiveIntegerField(null=True, blank=True)
    is_default = models.BooleanField(default=False)
    position = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "product_variants"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "sku"], name="uniq_variant_sku"),
            models.UniqueConstraint(
                fields=["product"], condition=Q(is_default=True), name="one_default_variant"
            ),
            models.UniqueConstraint(fields=["product", "options"], name="uniq_variant_options"),
            models.CheckConstraint(condition=Q(price__gte=0), name="variant_price_not_negative"),
            models.CheckConstraint(
                condition=Q(compare_at_price__isnull=True) | Q(compare_at_price__gt=models.F("price")),
                name="compare_at_above_price",
            ),
            models.CheckConstraint(condition=Q(cost__isnull=True) | Q(cost__gte=0), name="cost_not_negative"),
        ]

    def __str__(self) -> str:
        return self.sku


class ProductImage(TenantOwnedModel):
    class Status(models.TextChoices):
        PROCESSING = "processing"
        READY = "ready"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    variant = models.ForeignKey(
        ProductVariant, on_delete=models.SET_NULL, null=True, blank=True, related_name="images"
    )
    storage_key = models.CharField(max_length=255, help_text="Prefix; the original is {key}/original.")
    alt = models.CharField(max_length=200, blank=True)
    position = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PROCESSING)
    sizes = models.JSONField(default=dict, blank=True, help_text='{"200": "<key>", "600": ..., "1200": ...}')
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    bytes = models.BigIntegerField(default=0, help_text="Original plus resized files (plan storage limit).")

    class Meta:
        db_table = "product_images"
        indexes = [models.Index(fields=["tenant", "product", "position"], name="product_image_order")]

    def __str__(self) -> str:
        return self.storage_key


class CatalogJob(TenantOwnedModel):
    """Async CSV import or export (FR-CAT-05)."""

    class Kind(models.TextChoices):
        IMPORT = "import"
        EXPORT = "export"

    class Status(models.TextChoices):
        PENDING = "pending"
        RUNNING = "running"
        DONE = "done"
        FAILED = "failed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    kind = models.CharField(max_length=8, choices=Kind.choices)
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.PENDING)
    created_by = models.ForeignKey("accounts.User", on_delete=models.SET_NULL, null=True, related_name="+")
    input_key = models.CharField(max_length=255, blank=True)
    result_key = models.CharField(max_length=255, blank=True, help_text="Export file or import error report.")
    summary = models.JSONField(default=dict, blank=True)
    error = models.CharField(max_length=255, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "catalog_jobs"

    def __str__(self) -> str:
        return f"{self.kind}:{self.pk}"
