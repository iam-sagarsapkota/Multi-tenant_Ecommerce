"""Catalog writes (FR-CAT-01 to 04). Every function runs inside the store's tenant context."""

import re
import uuid
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Max, Model
from django.utils.text import slugify
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.billing.limits import check_limit
from apps.tenants.models import Tenant
from apps.tenants.services import mark_step_done
from core.api.exceptions import ApiError
from core.audit import services as audit
from core.storage import get_storage

from .html import sanitize
from .models import (
    MAX_CATEGORY_DEPTH,
    MAX_IMAGES,
    MAX_OPTION_TYPES,
    MAX_VARIANTS,
    Category,
    Product,
    ProductImage,
    ProductVariant,
)

IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # FR-CAT-04
UPLOAD_URL_TTL = 15 * 60
MB = 1024 * 1024


def not_found(what: str) -> ApiError:
    # 404, never 403, for other tenants' ids (PRD §9).
    return ApiError("not_found", f"{what} not found.", status_code=status.HTTP_404_NOT_FOUND)


def _unique_slug(model: type[Model], tenant: Tenant, wanted: str, *, exclude: Any = None) -> str:
    base = (slugify(wanted) or "item")[:120].strip("-") or "item"
    taken = set(
        model._default_manager.filter(tenant=tenant, slug__startswith=base)
        .exclude(pk=exclude)
        .values_list("slug", flat=True)
    )
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def _explicit_slug(model: type[Model], tenant: Tenant, slug: str, *, exclude: Any = None) -> str:
    slug = slugify(slug)
    if not slug:
        raise ValidationError({"slug": ["Use letters, digits or hyphens."]})
    if model._default_manager.filter(tenant=tenant, slug=slug).exclude(pk=exclude).exists():
        raise ValidationError({"slug": ["This slug is already used."]})
    return slug


def _reorder(queryset: Any, ids: list[uuid.UUID], what: str) -> None:
    """Drag-to-reorder: `ids` must list every sibling exactly once, in the new order."""
    current = {row.pk: row for row in queryset.select_for_update()}
    if len(ids) != len(set(ids)) or set(ids) != set(current):
        raise ValidationError({"ids": [f"Send every {what} in this list exactly once."]})
    for position, pk in enumerate(ids):
        current[pk].position = position
    queryset.model.objects.bulk_update(current.values(), ["position"])


# --- categories (FR-CAT-01) ----------------------------------------------------------------


def _depth(category: Category | None) -> int:
    """Level of a category: 1 for a top-level one, 0 for "no parent"."""
    depth = 0
    while category is not None:
        depth += 1
        category = category.parent
    return depth


def _height(category: Category) -> int:
    """Levels in the subtree rooted here (1 for a leaf)."""
    children = list(Category.objects.filter(parent=category))
    return 1 + max((_height(c) for c in children), default=0)


def _category(tenant: Tenant, pk: Any) -> Category:
    category = Category.objects.filter(tenant=tenant, pk=pk).first()
    if category is None:
        raise not_found("Category")
    return category


def _parent(tenant: Tenant, parent_id: Any) -> Category | None:
    if parent_id is None:
        return None
    parent = Category.objects.filter(tenant=tenant, pk=parent_id).first()
    if parent is None:
        raise ValidationError({"parent_id": ["Unknown category."]})
    return parent


def create_category(
    *, tenant: Tenant, name: str, parent_id: Any = None, slug: str = "", is_active: bool = True
) -> Category:
    parent = _parent(tenant, parent_id)
    if _depth(parent) + 1 > MAX_CATEGORY_DEPTH:
        raise ValidationError(
            {"parent_id": [f"Categories can be nested at most {MAX_CATEGORY_DEPTH} levels."]}
        )
    with transaction.atomic():
        last = Category.objects.filter(tenant=tenant, parent=parent).aggregate(m=Max("position"))["m"]
        return Category.objects.create(
            tenant=tenant,
            parent=parent,
            name=name,
            slug=_explicit_slug(Category, tenant, slug) if slug else _unique_slug(Category, tenant, name),
            is_active=is_active,
            position=0 if last is None else last + 1,
        )


def update_category(*, tenant: Tenant, category_id: Any, **fields: Any) -> Category:
    with transaction.atomic():
        category = _category(tenant, category_id)
        if "parent_id" in fields:
            parent = _parent(tenant, fields.pop("parent_id"))
            node: Category | None = parent
            while node is not None:
                if node.pk == category.pk:
                    raise ValidationError({"parent_id": ["A category can't move inside itself."]})
                node = node.parent
            if _depth(parent) + _height(category) > MAX_CATEGORY_DEPTH:
                raise ValidationError(
                    {"parent_id": [f"Categories can be nested at most {MAX_CATEGORY_DEPTH} levels."]}
                )
            if parent != category.parent:
                last = Category.objects.filter(tenant=tenant, parent=parent).aggregate(m=Max("position"))["m"]
                category.parent, category.position = parent, 0 if last is None else last + 1
        if fields.get("slug"):
            category.slug = _explicit_slug(Category, tenant, fields.pop("slug"), exclude=category.pk)
        fields.pop("slug", None)
        for key, value in fields.items():
            setattr(category, key, value)
        category.save()
    return category


def delete_category(*, tenant: Tenant, category_id: Any) -> None:
    """Confirmed rule: blocked while it has subcategories; its products become uncategorised."""
    category = _category(tenant, category_id)
    if Category.objects.filter(parent=category).exists():
        raise ApiError(
            "category_has_children",
            "Move or delete its subcategories first.",
            status_code=status.HTTP_409_CONFLICT,
        )
    category.delete()  # products.category_id is ON DELETE SET NULL


def reorder_categories(*, tenant: Tenant, parent_id: Any, ids: list[uuid.UUID]) -> None:
    parent = _parent(tenant, parent_id)
    with transaction.atomic():
        _reorder(Category.objects.filter(tenant=tenant, parent=parent), ids, "category under this parent")


# --- options and variants (FR-CAT-03) ------------------------------------------------------


def clean_options(options: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(options) > MAX_OPTION_TYPES:
        raise ValidationError({"options": [f"Use at most {MAX_OPTION_TYPES} option types."]})
    cleaned, names = [], set()
    for option in options:
        name = str(option.get("name", "")).strip()
        values = [str(v).strip() for v in option.get("values", [])]
        if not name or name.lower() in names:
            raise ValidationError({"options": ["Each option type needs a different name."]})
        if not values or any(not v for v in values) or len({v.lower() for v in values}) != len(values):
            raise ValidationError({"options": [f"{name}: list each value once, none empty."]})
        names.add(name.lower())
        cleaned.append({"name": name, "values": values})
    return cleaned


def _check_variant_options(product: Product, options: dict[str, str]) -> dict[str, str]:
    allowed = {o["name"]: o["values"] for o in product.options}
    if set(options) != set(allowed):
        wanted = ", ".join(allowed) or "none"
        raise ValidationError({"options": [f"Give exactly one value for each option type ({wanted})."]})
    for name, value in options.items():
        if value not in allowed[name]:
            raise ValidationError({"options": [f"{value!r} is not a value of {name}."]})
    return dict(options)


def _save_variant(variant: ProductVariant) -> ProductVariant:
    try:
        with transaction.atomic():
            variant.save()
    except IntegrityError as exc:
        text = str(exc)
        if "uniq_variant_sku" in text:
            raise ValidationError({"sku": ["This SKU is already used in your store."]}) from exc
        if "uniq_variant_options" in text:
            raise ValidationError({"options": ["Another variant already has these options."]}) from exc
        if "compare_at_above_price" in text:
            raise ValidationError({"compare_at_price": ["Must be higher than the price."]}) from exc
        raise
    return variant


VARIANT_FIELDS = ("sku", "price", "compare_at_price", "cost", "weight_g")


def add_variant(*, product: Product, data: dict[str, Any]) -> ProductVariant:
    if ProductVariant.objects.filter(product=product).count() >= MAX_VARIANTS:
        raise ApiError(
            "variant_limit",
            f"A product can have at most {MAX_VARIANTS} variants.",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    has_default = ProductVariant.objects.filter(product=product, is_default=True).exists()
    last = ProductVariant.objects.filter(product=product).aggregate(m=Max("position"))["m"]
    variant = ProductVariant(
        tenant=product.tenant,
        product=product,
        options=_check_variant_options(product, data.get("options", {})),
        is_default=not has_default,
        position=0 if last is None else last + 1,
        **{k: data.get(k) for k in VARIANT_FIELDS},
    )
    return _save_variant(variant)


def _variant(product: Product, variant_id: Any) -> ProductVariant:
    variant = ProductVariant.objects.select_for_update().filter(product=product, pk=variant_id).first()
    if variant is None:
        raise not_found("Variant")
    return variant


def update_variant(
    *, product: Product, variant_id: Any, actor: User | None, data: dict[str, Any]
) -> ProductVariant:
    with transaction.atomic():
        variant = _variant(product, variant_id)
        old_price = variant.price
        for key in VARIANT_FIELDS:
            if key in data:
                setattr(variant, key, data[key])
        if "options" in data:
            variant.options = _check_variant_options(product, data["options"])
        if data.get("is_default"):
            ProductVariant.objects.filter(product=product, is_default=True).exclude(pk=variant.pk).update(
                is_default=False
            )
            variant.is_default = True
        _save_variant(variant)
        if variant.price != old_price:  # FR-AUD-01: price changes are audited
            audit.record(
                action="catalog.price_changed",
                actor=actor,
                target=variant,
                changes={"sku": variant.sku, "price": [old_price, variant.price]},
            )
    return variant


def delete_variant(*, product: Product, variant_id: Any) -> None:
    with transaction.atomic():
        variant = _variant(product, variant_id)
        if ProductVariant.objects.filter(product=product).count() == 1:
            raise ApiError(
                "last_variant", "A product needs at least one variant.", status_code=status.HTTP_409_CONFLICT
            )
        variant.delete()
        if variant.is_default:
            first = ProductVariant.objects.filter(product=product).order_by("position", "created_at").first()
            if first is not None:
                first.is_default = True
                first.save(update_fields=["is_default", "updated_at"])


# --- products (FR-CAT-02) ------------------------------------------------------------------


def product_for_update(tenant: Tenant, product_id: Any) -> Product:
    product = Product.objects.select_for_update().filter(tenant=tenant, pk=product_id).first()
    if product is None:
        raise not_found("Product")
    return product


def on_status_change(tenant: Tenant, old: str | None, new: str) -> None:
    if new == Product.Status.ACTIVE and old != Product.Status.ACTIVE:
        mark_step_done(tenant=tenant, step="first_product")  # confirmed: first *active* product


def _clean_seo(seo: dict[str, Any]) -> dict[str, str]:
    title, description = str(seo.get("title", "")).strip(), str(seo.get("description", "")).strip()
    if len(title) > 70 or len(description) > 320:
        raise ValidationError({"seo": ["SEO title max 70 and description max 320 characters."]})
    return {"title": title, "description": description}


def create_product(
    *,
    tenant: Tenant,
    actor: User | None,
    name: str,
    variants: list[dict[str, Any]],
    slug: str = "",
    description: str = "",
    status: str = Product.Status.DRAFT,
    category_id: Any = None,
    is_taxable: bool = True,
    seo: dict[str, Any] | None = None,
    options: list[dict[str, Any]] | None = None,
) -> Product:
    if status != Product.Status.ARCHIVED:
        check_limit(tenant=tenant, resource="products")
    if not variants:
        raise ValidationError({"variants": ["Add at least one variant (price and SKU)."]})
    with transaction.atomic():
        product = Product.objects.create(
            tenant=tenant,
            name=name,
            slug=_explicit_slug(Product, tenant, slug) if slug else _unique_slug(Product, tenant, name),
            description=sanitize(description),
            status=status,
            category=_category(tenant, category_id) if category_id else None,
            is_taxable=is_taxable,
            seo=_clean_seo(seo or {}),
            options=clean_options(options or []),
        )
        for data in variants:
            add_variant(product=product, data=data)
        on_status_change(tenant, None, status)
        audit.record(action="catalog.product_created", actor=actor, target=product, changes={"name": name})
    return product


def apply_product_fields(product: Product, fields: dict[str, Any]) -> str:
    """Set product fields in place (no save). Returns the previous status."""
    old_status = product.status
    if "slug" in fields:
        slug = fields.pop("slug")
        if slug and slugify(slug) != product.slug:
            product.slug = _explicit_slug(Product, product.tenant, slug, exclude=product.pk)
    if "description" in fields:
        product.description = sanitize(fields.pop("description"))
    if "seo" in fields:
        product.seo = _clean_seo(fields.pop("seo"))
    if "category_id" in fields:
        category_id = fields.pop("category_id")
        product.category = _category(product.tenant, category_id) if category_id else None
    if "options" in fields:
        product.options = clean_options(fields.pop("options"))
        for variant in ProductVariant.objects.filter(product=product):
            try:
                _check_variant_options(product, variant.options)
            except ValidationError as exc:
                raise ValidationError(
                    {"options": [f"Variant {variant.sku} doesn't fit the new options; change it first."]}
                ) from exc
    for key, value in fields.items():
        setattr(product, key, value)
    if old_status == Product.Status.ARCHIVED and product.status != Product.Status.ARCHIVED:
        check_limit(tenant=product.tenant, resource="products")  # un-archiving uses a slot again
    return old_status


def update_product(
    *, tenant: Tenant, actor: User | None, product_id: Any, version: int, **fields: Any
) -> Product:
    """PRD §9 optimistic concurrency: the caller sends the version it read; stale → 409."""
    with transaction.atomic():
        product = product_for_update(tenant, product_id)
        if product.version != version:
            raise ApiError(
                "stale_version",
                "Someone else changed this product. Reload it and try again.",
                status_code=status.HTTP_409_CONFLICT,
                details={"current_version": product.version},
            )
        old_status = apply_product_fields(product, fields)
        product.version += 1
        product.save()
        on_status_change(tenant, old_status, product.status)
        if old_status != product.status:
            audit.record(
                action="catalog.product_status_changed",
                actor=actor,
                target=product,
                changes={"status": [old_status, product.status]},
            )
    return product


def delete_product(*, tenant: Tenant, actor: User | None, product_id: Any) -> None:
    """Confirmed rule: only drafts can be deleted; everything else is archived instead.
    shortcut: "never ordered" is checked from step 11, when orders exist."""
    with transaction.atomic():
        product = product_for_update(tenant, product_id)
        if product.status != Product.Status.DRAFT:
            raise ApiError(
                "archive_instead",
                "Only draft products can be deleted. Archive this product instead.",
                status_code=status.HTTP_409_CONFLICT,
            )
        keys = [k for image in ProductImage.objects.filter(product=product) for k in image_keys(image)]
        audit.record(
            action="catalog.product_deleted", actor=actor, target=product, changes={"name": product.name}
        )
        product.delete()
        if keys:
            transaction.on_commit(lambda: get_storage().delete(keys))


# --- images (FR-CAT-04) --------------------------------------------------------------------


def image_prefix(product: Product) -> str:
    return f"tenants/{product.tenant_id}/products/{product.pk}/"


def image_keys(image: ProductImage) -> list[str]:
    return [f"{image.storage_key}/original", *image.sizes.values()]


def _image_room(product: Product, adding_bytes: int) -> None:
    if ProductImage.objects.filter(product=product).count() >= MAX_IMAGES:
        raise ApiError(
            "image_limit",
            f"A product can have at most {MAX_IMAGES} images.",
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    check_limit(tenant=product.tenant, resource="storage_mb", adding=-(-adding_bytes // MB))


def request_image_upload(*, tenant: Tenant, product_id: Any, content_type: str, size: int) -> dict[str, Any]:
    """Step 1: a presigned POST the browser uses to upload straight to storage."""
    product = Product.objects.filter(tenant=tenant, pk=product_id).first()
    if product is None:
        raise not_found("Product")
    if content_type not in IMAGE_TYPES:
        raise ValidationError({"content_type": ["Use a JPEG, PNG or WebP image."]})
    if not 0 < size <= MAX_IMAGE_BYTES:
        raise ValidationError({"size": ["Images can be at most 5 MB."]})
    _image_room(product, size)
    key = f"{image_prefix(product)}{uuid.uuid7()}"
    upload = get_storage().presigned_post(
        f"{key}/original", content_type=content_type, max_bytes=MAX_IMAGE_BYTES, expires=UPLOAD_URL_TTL
    )
    return {"key": key, "upload": upload, "expires_in": UPLOAD_URL_TTL}


def add_image(
    *, tenant: Tenant, product_id: Any, key: str, alt: str = "", variant_id: Any = None
) -> ProductImage:
    """Step 2: after the upload, register it; resizing runs in the background (media queue)."""
    from .tasks import process_product_image

    with transaction.atomic():
        product = product_for_update(tenant, product_id)
        # The key must be one we issued for this product, so nobody can attach another store's file.
        if not re.fullmatch(re.escape(image_prefix(product)) + r"[0-9a-f-]{36}", key):
            raise ValidationError({"key": ["Unknown upload."]})
        if ProductImage.objects.filter(storage_key=key).exists():
            raise ValidationError({"key": ["This upload is already attached."]})
        size = get_storage().size(f"{key}/original")
        if size is None:
            raise ValidationError({"key": ["Upload the file first."]})
        if size > MAX_IMAGE_BYTES:
            raise ValidationError({"key": ["Images can be at most 5 MB."]})
        _image_room(product, size)
        variant = _variant(product, variant_id) if variant_id else None
        last = ProductImage.objects.filter(product=product).aggregate(m=Max("position"))["m"]
        image = ProductImage.objects.create(
            tenant=tenant,
            product=product,
            variant=variant,
            storage_key=key,
            alt=alt,
            bytes=size,
            position=0 if last is None else last + 1,
        )
        transaction.on_commit(
            lambda: process_product_image.delay(tenant_id=str(tenant.pk), image_id=str(image.pk))
        )
    return image


def _image(product: Product, image_id: Any) -> ProductImage:
    image = ProductImage.objects.filter(product=product, pk=image_id).first()
    if image is None:
        raise not_found("Image")
    return image


def update_image(*, product: Product, image_id: Any, data: dict[str, Any]) -> ProductImage:
    image = _image(product, image_id)
    if "alt" in data:
        image.alt = data["alt"]
    if "variant_id" in data:
        image.variant = _variant(product, data["variant_id"]) if data["variant_id"] else None
    image.save()
    return image


def delete_image(*, product: Product, image_id: Any) -> None:
    image = _image(product, image_id)
    keys = image_keys(image)
    image.delete()
    transaction.on_commit(lambda: get_storage().delete(keys))


def reorder_images(*, product: Product, ids: list[uuid.UUID]) -> None:
    _reorder(ProductImage.objects.filter(product=product), ids, "image of this product")
