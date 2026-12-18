"""Bulk CSV import and export of products (FR-CAT-05), run as background jobs.

One row per variant. Prices are rupees ("1250" or "1250.50") because people edit these files
in spreadsheets; the API itself uses paisa. Import (confirmed rule): a known SKU updates that
variant and its product, a new SKU creates it; a bad row is skipped and listed in an error
report, and the other rows still import. On update, an empty cell means "leave unchanged".
"""

import csv
import io
import logging
from decimal import Decimal, InvalidOperation
from typing import Any

from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework.exceptions import APIException, ValidationError

from apps.accounts.models import User
from apps.tenants.models import Tenant
from core.api.exceptions import ApiError
from core.storage import get_storage

from . import services
from .models import CatalogJob, Category, Product, ProductVariant

log = logging.getLogger(__name__)
MAX_FILE_BYTES = 10 * 1024 * 1024
OPTION_COLUMNS = [c for i in (1, 2, 3) for c in (f"option{i}_name", f"option{i}_value")]
COLUMNS = [
    "product_slug",
    "name",
    "status",
    "category_slug",
    "description",
    "is_taxable",
    "seo_title",
    "seo_description",
    *OPTION_COLUMNS,
    "sku",
    "price",
    "compare_at_price",
    "cost",
    "weight_g",
]
TRUE, FALSE = {"true", "yes", "1", "y"}, {"false", "no", "0", "n"}


# --- starting jobs (API) -------------------------------------------------------------------


def _job_key(job: CatalogJob, name: str) -> str:
    return f"tenants/{job.tenant_id}/catalog-jobs/{job.pk}/{name}"


def _enqueue(job: CatalogJob) -> None:
    from .tasks import run_catalog_job

    transaction.on_commit(lambda: run_catalog_job.delay(tenant_id=str(job.tenant_id), job_id=str(job.pk)))


def start_import(*, tenant: Tenant, actor: User, file: UploadedFile) -> CatalogJob:
    if not (file.name or "").lower().endswith(".csv"):
        raise ValidationError({"file": ["Upload a .csv file."]})
    if (file.size or 0) > MAX_FILE_BYTES:
        raise ValidationError({"file": ["The file can be at most 10 MB."]})
    with transaction.atomic():
        job = CatalogJob.objects.create(tenant=tenant, kind=CatalogJob.Kind.IMPORT, created_by=actor)
        job.input_key = _job_key(job, "input.csv")
        job.save(update_fields=["input_key"])
        get_storage().put(job.input_key, file.read(), content_type="text/csv")
        _enqueue(job)
    return job


def start_export(*, tenant: Tenant, actor: User) -> CatalogJob:
    with transaction.atomic():
        job = CatalogJob.objects.create(tenant=tenant, kind=CatalogJob.Kind.EXPORT, created_by=actor)
        _enqueue(job)
    return job


# --- worker --------------------------------------------------------------------------------


def run_job(*, tenant: Tenant, job: CatalogJob) -> None:
    if job.status in (CatalogJob.Status.DONE, CatalogJob.Status.FAILED):
        return
    job.status = CatalogJob.Status.RUNNING
    job.save(update_fields=["status", "updated_at"])
    try:
        if job.kind == CatalogJob.Kind.EXPORT:
            job.result_key = _job_key(job, "products.csv")
            get_storage().put(job.result_key, export_csv(tenant), content_type="text/csv")
        else:
            summary, report = import_csv(tenant, job.created_by, get_storage().read(job.input_key))
            job.summary = summary
            if report:
                job.result_key = _job_key(job, "errors.csv")
                get_storage().put(job.result_key, report, content_type="text/csv")
        job.status = CatalogJob.Status.DONE
    except ValueError as exc:  # unreadable file: tell the merchant why
        job.status, job.error = CatalogJob.Status.FAILED, str(exc)[:255]
    except Exception:
        log.exception("catalog job %s failed", job.pk)
        job.status, job.error = CatalogJob.Status.FAILED, "Something went wrong. Please try again."
    job.finished_at = timezone.now()
    job.save()


# --- export --------------------------------------------------------------------------------


def _rupees(paisa: int | None) -> str:
    return "" if paisa is None else f"{Decimal(paisa) / 100:.2f}"


def export_csv(tenant: Tenant) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=COLUMNS)
    writer.writeheader()
    variants = (
        ProductVariant.objects.filter(tenant=tenant)
        .select_related("product__category")
        .order_by("product__created_at", "-is_default", "position")
    )
    for v in variants.iterator(chunk_size=500):
        p = v.product
        row = {
            "product_slug": p.slug,
            "name": p.name,
            "status": p.status,
            "category_slug": p.category.slug if p.category else "",
            "description": p.description,
            "is_taxable": "true" if p.is_taxable else "false",
            "seo_title": p.seo.get("title", ""),
            "seo_description": p.seo.get("description", ""),
            "sku": v.sku,
            "price": _rupees(v.price),
            "compare_at_price": _rupees(v.compare_at_price),
            "cost": _rupees(v.cost),
            "weight_g": "" if v.weight_g is None else str(v.weight_g),
        }
        for i, (name, value) in enumerate(v.options.items(), start=1):
            row[f"option{i}_name"], row[f"option{i}_value"] = name, value
        writer.writerow(row)
    return out.getvalue().encode("utf-8-sig")  # BOM: Excel opens UTF-8 (Nepali text) correctly


# --- import --------------------------------------------------------------------------------


def _paisa(row: dict[str, str], field: str) -> int | None:
    value = row.get(field, "").strip().replace(",", "")
    if not value:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        raise ValidationError({field: ["Enter an amount like 1250 or 1250.50."]}) from None
    if amount < 0 or amount != amount.quantize(Decimal("0.01")):
        raise ValidationError({field: ["Enter an amount like 1250 or 1250.50."]})
    return int(amount * 100)


def _variant_data(row: dict[str, str]) -> dict[str, Any]:
    data: dict[str, Any] = {"sku": row["sku"].strip()}
    for field in ("price", "compare_at_price", "cost"):
        if (amount := _paisa(row, field)) is not None:
            data[field] = amount
    if weight := row.get("weight_g", "").strip():
        if not weight.isdigit():
            raise ValidationError({"weight_g": ["Enter whole grams, like 250."]})
        data["weight_g"] = int(weight)
    options = {}
    for i in (1, 2, 3):
        name, value = row.get(f"option{i}_name", "").strip(), row.get(f"option{i}_value", "").strip()
        if bool(name) != bool(value):
            raise ValidationError(
                {f"option{i}_name": ["Fill both the option name and its value, or neither."]}
            )
        if name:
            options[name] = value
    data["options"] = options
    return data


def _product_fields(tenant: Tenant, row: dict[str, str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if name := row.get("name", "").strip():
        fields["name"] = name
    if state := row.get("status", "").strip().lower():
        if state not in Product.Status.values:
            raise ValidationError({"status": ["Use draft, active or archived."]})
        fields["status"] = state
    if category_slug := row.get("category_slug", "").strip():
        category = Category.objects.filter(tenant=tenant, slug=category_slug).first()
        if category is None:
            raise ValidationError({"category_slug": [f"No category with slug {category_slug!r}."]})
        fields["category_id"] = category.pk
    if description := row.get("description", "").strip():
        fields["description"] = description
    if taxable := row.get("is_taxable", "").strip().lower():
        if taxable not in TRUE | FALSE:
            raise ValidationError({"is_taxable": ["Use true or false."]})
        fields["is_taxable"] = taxable in TRUE
    title, seo_description = row.get("seo_title", "").strip(), row.get("seo_description", "").strip()
    if title or seo_description:
        fields["seo"] = {"title": title, "description": seo_description}
    return fields


def _merge_options(product: Product, options: dict[str, str]) -> None:
    """Add this row's option values to the product. The option *types* must match its variants."""
    names = [o["name"] for o in product.options]
    has_variants = ProductVariant.objects.filter(product=product).exists()
    if (names or has_variants) and set(names) != set(options):
        raise ValidationError(
            {"option1_name": [f"This product's options are: {', '.join(names) or 'none'}."]}
        )
    merged = {o["name"]: list(o["values"]) for o in product.options}
    for name, value in options.items():
        values = merged.setdefault(name, [])
        if value not in values:
            values.append(value)
    product.options = services.clean_options([{"name": n, "values": v} for n, v in merged.items()])


def _import_row(tenant: Tenant, actor: User | None, row: dict[str, str]) -> str:
    if not row.get("sku", "").strip():
        raise ValidationError({"sku": ["Every row needs a SKU."]})
    variant = _variant_data(row)
    fields = _product_fields(tenant, row)
    existing = ProductVariant.objects.filter(tenant=tenant, sku=variant["sku"]).first()
    if existing is not None:
        product = services.product_for_update(tenant, existing.product_id)
        if variant["options"] or product.options:
            _merge_options(product, variant["options"])
        else:
            variant.pop("options")
        _save_product(tenant, product, fields)
        services.update_variant(product=product, variant_id=existing.pk, actor=actor, data=variant)
        return "updated"

    if "price" not in variant:
        raise ValidationError({"price": ["New variants need a price."]})
    slug = slugify(row.get("product_slug", "").strip() or fields.get("name", ""))
    target = Product.objects.select_for_update().filter(tenant=tenant, slug=slug).first() if slug else None
    if target is None:
        if "name" not in fields:
            raise ValidationError({"name": ["New products need a name."]})
        options = [{"name": n, "values": [v]} for n, v in variant["options"].items()]
        services.create_product(
            tenant=tenant, actor=actor, slug=slug, options=options, variants=[variant], **fields
        )
        return "created"
    _merge_options(target, variant["options"])
    _save_product(tenant, target, fields)
    services.add_variant(product=target, data=variant)
    return "created"


def _save_product(tenant: Tenant, product: Product, fields: dict[str, Any]) -> None:
    old_status = services.apply_product_fields(product, dict(fields))
    product.version += 1
    product.save()
    services.on_status_change(tenant, old_status, product.status)


def _message(exc: Exception) -> str:
    detail = exc.detail if isinstance(exc, APIException) else str(exc)
    if isinstance(detail, dict):
        return "; ".join(
            f"{k}: {' '.join(map(str, v)) if isinstance(v, list) else v}" for k, v in detail.items()
        )
    if isinstance(detail, list):
        return " ".join(map(str, detail))
    return str(detail)


def import_csv(tenant: Tenant, actor: User | None, data: bytes) -> tuple[dict[str, int], bytes | None]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Save the file as CSV UTF-8 and upload it again.") from None
    reader = csv.DictReader(io.StringIO(text))
    headers = set(reader.fieldnames or [])
    missing = {"sku", "price"} - headers
    if missing or not headers & {"name", "product_slug"}:
        raise ValueError(
            "The file needs the columns sku, price and name (or product_slug). "
            "Export a file to see the format."
        )
    summary = {"rows": 0, "created": 0, "updated": 0, "failed": 0}
    errors: list[dict[str, str]] = []
    for number, row in enumerate(reader, start=2):  # row 1 is the header
        row = {k: (v or "") for k, v in row.items() if k}
        summary["rows"] += 1
        try:
            with transaction.atomic():  # one row fails alone
                summary[_import_row(tenant, actor, row)] += 1
        except (ValidationError, ApiError) as exc:
            summary["failed"] += 1
            errors.append(
                {"row": str(number), **{c: row.get(c, "") for c in COLUMNS}, "error": _message(exc)}
            )
    if not errors:
        return summary, None
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=["row", *COLUMNS, "error"])
    writer.writeheader()
    writer.writerows(errors)
    return summary, out.getvalue().encode("utf-8-sig")


def result_url(job: CatalogJob) -> str | None:
    if not job.result_key:
        return None
    name = "products.csv" if job.kind == CatalogJob.Kind.EXPORT else "import-errors.csv"
    return get_storage().presigned_get(job.result_key, expires=3600, filename=name)
