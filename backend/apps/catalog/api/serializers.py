from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.money import Money
from core.storage import public_url

from .. import csv_io
from ..models import CatalogJob, Category, Product, ProductImage, ProductVariant

# --- categories ----------------------------------------------------------------------------


class CategorySerializer(serializers.ModelSerializer[Category]):
    parent_id = serializers.UUIDField(allow_null=True)

    class Meta:
        model = Category
        fields = ("id", "parent_id", "name", "slug", "position", "is_active")
        read_only_fields = fields


class CategoryInputSerializer(serializers.Serializer[None]):
    name = serializers.CharField(max_length=120)
    parent_id = serializers.UUIDField(allow_null=True, required=False)
    slug = serializers.CharField(max_length=140, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


class ReorderSerializer(serializers.Serializer[None]):
    """Every sibling's id, in the new order (drag-to-reorder)."""

    parent_id = serializers.UUIDField(allow_null=True, required=False, default=None)
    ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)


# --- products ------------------------------------------------------------------------------


class OptionSerializer(serializers.Serializer[None]):
    name = serializers.CharField(max_length=40)
    values = serializers.ListField(child=serializers.CharField(max_length=60), min_length=1, max_length=100)


class SeoSerializer(serializers.Serializer[None]):
    title = serializers.CharField(max_length=70, allow_blank=True, required=False, default="")
    description = serializers.CharField(max_length=320, allow_blank=True, required=False, default="")


class VariantSerializer(serializers.ModelSerializer[ProductVariant]):
    options = serializers.DictField(child=serializers.CharField())
    price = Money()
    compare_at_price = Money(allow_null=True)
    cost = Money(allow_null=True)

    class Meta:
        model = ProductVariant
        fields = ("id", "sku", "options", "price", "compare_at_price", "cost", "weight_g", "is_default")
        read_only_fields = fields


class VariantInputSerializer(serializers.Serializer[None]):
    """Amounts in paisa (integer), like every API amount."""

    sku = serializers.CharField(max_length=64)
    options = serializers.DictField(child=serializers.CharField(max_length=60), required=False, default=dict)
    price = serializers.IntegerField(min_value=0)
    compare_at_price = serializers.IntegerField(min_value=0, allow_null=True, required=False, default=None)
    cost = serializers.IntegerField(min_value=0, allow_null=True, required=False, default=None)
    weight_g = serializers.IntegerField(min_value=0, allow_null=True, required=False, default=None)


class VariantUpdateSerializer(VariantInputSerializer):
    is_default = serializers.BooleanField(required=False)


class ImageSerializer(serializers.ModelSerializer[ProductImage]):
    variant_id = serializers.UUIDField(allow_null=True)
    urls = serializers.SerializerMethodField(
        help_text="Public WebP URLs by width (200, 600, 1200) once ready."
    )

    class Meta:
        model = ProductImage
        fields = ("id", "status", "alt", "position", "variant_id", "width", "height", "urls")
        read_only_fields = fields

    def get_urls(self, obj: ProductImage) -> dict[str, str]:
        return {width: public_url(key) for width, key in obj.sizes.items()}


class ProductSerializer(serializers.ModelSerializer[Product]):
    category_id = serializers.UUIDField(allow_null=True)
    seo = SeoSerializer()
    options = OptionSerializer(many=True)
    variants = VariantSerializer(many=True)
    images = ImageSerializer(many=True)

    class Meta:
        model = Product
        fields = (
            "id",
            "name",
            "slug",
            "description",
            "status",
            "category_id",
            "is_taxable",
            "seo",
            "options",
            "version",
            "variants",
            "images",
            "created_at",
            "updated_at",
        )
        read_only_fields = fields


class ProductFieldsSerializer(serializers.Serializer[None]):
    name = serializers.CharField(max_length=200)
    slug = serializers.CharField(max_length=220, required=False, allow_blank=True)
    description = serializers.CharField(required=False, allow_blank=True, max_length=50_000)
    status = serializers.ChoiceField(choices=Product.Status.choices, required=False)
    category_id = serializers.UUIDField(allow_null=True, required=False)
    is_taxable = serializers.BooleanField(required=False)
    seo = SeoSerializer(required=False)
    options = OptionSerializer(many=True, required=False)


class ProductCreateSerializer(ProductFieldsSerializer):
    variants = VariantInputSerializer(many=True, allow_empty=False)


class ProductUpdateSerializer(ProductFieldsSerializer):
    """Send only what changes, plus the `version` you last read (stale → 409)."""

    version = serializers.IntegerField(min_value=1)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, partial=True, **kwargs)

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "version" not in attrs:  # partial=True would otherwise let it be skipped
            raise serializers.ValidationError({"version": ["Send the version you last read."]})
        return attrs


# --- images --------------------------------------------------------------------------------


class UploadRequestSerializer(serializers.Serializer[None]):
    content_type = serializers.ChoiceField(choices=["image/jpeg", "image/png", "image/webp"])
    size = serializers.IntegerField(min_value=1, help_text="File size in bytes (max 5 MB).")


# A serializer can't declare a field called "fields" (DRF uses that name), so describe it directly.
@extend_schema_field(
    {
        "type": "object",
        "properties": {
            "url": {"type": "string", "format": "uri"},
            "fields": {"type": "object", "additionalProperties": {"type": "string"}},
        },
        "required": ["url", "fields"],
    }
)
class PresignedPostField(serializers.DictField):
    pass


class UploadTicketSerializer(serializers.Serializer[None]):
    """POST the file to upload.url as multipart form data: every upload.fields entry, then `file`."""

    key = serializers.CharField()
    upload = PresignedPostField()
    expires_in = serializers.IntegerField()


class ImageCreateSerializer(serializers.Serializer[None]):
    key = serializers.CharField(max_length=255)
    alt = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")
    variant_id = serializers.UUIDField(allow_null=True, required=False, default=None)


class ImageUpdateSerializer(serializers.Serializer[None]):
    alt = serializers.CharField(max_length=200, required=False, allow_blank=True)
    variant_id = serializers.UUIDField(allow_null=True, required=False)


class ImageReorderSerializer(serializers.Serializer[None]):
    ids = serializers.ListField(child=serializers.UUIDField(), allow_empty=False)


# --- CSV jobs ------------------------------------------------------------------------------


class ImportUploadSerializer(serializers.Serializer[None]):
    file = serializers.FileField()


class JobSerializer(serializers.ModelSerializer[CatalogJob]):
    result_url = serializers.SerializerMethodField(
        help_text="Export: the CSV. Import: the error report, if any rows failed. Link valid 1 hour."
    )

    class Meta:
        model = CatalogJob
        fields = ("id", "kind", "status", "summary", "error", "result_url", "created_at", "finished_at")
        read_only_fields = fields

    def get_result_url(self, obj: CatalogJob) -> str | None:
        return csv_io.result_url(obj) if obj.status == CatalogJob.Status.DONE else None
