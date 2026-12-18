"""Step 7: FR-CAT-01 to 05 (categories, products, variants, images, CSV)."""

import csv
import io

import pytest
from PIL import Image

from apps.accounts.services import issue_session
from apps.billing.models import Subscription
from apps.catalog import csv_io, services
from apps.catalog.models import CatalogJob, Category, Product, ProductImage, ProductVariant
from apps.tenants.models import Role, Tenant
from apps.tenants.tests.factories import MembershipFactory
from core.audit.models import AuditLog
from core.tenancy.context import tenant_context

pytestmark = pytest.mark.django_db
M = "/api/v1/merchant"


def _limits(ctx, **changes):
    plan = Subscription.all_tenants.get(tenant=ctx.tenant).plan
    plan.limits.update(changes)
    plan.save()


def _product(api, ctx, name="Tea", variants=None, **extra):
    body = {"name": name, "variants": variants or [{"sku": f"{name}-1".upper(), "price": 125_000}], **extra}
    return api.post(f"{M}/products/", body, format="json", **ctx.headers())


def _jpeg(width, height, fmt="JPEG") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (200, 120, 40)).save(buffer, fmt)
    return buffer.getvalue()


# --- FR-CAT-01 categories ------------------------------------------------------------------


def test_categories_nest_three_levels_with_unique_slugs(api, store_a):
    h = store_a.headers()
    top = api.post(f"{M}/categories/", {"name": "Tea"}, format="json", **h).json()
    mid = api.post(f"{M}/categories/", {"name": "Tea", "parent_id": top["id"]}, format="json", **h).json()
    leaf = api.post(f"{M}/categories/", {"name": "Green", "parent_id": mid["id"]}, format="json", **h)
    assert (top["slug"], mid["slug"], leaf.status_code) == ("tea", "tea-2", 201)
    too_deep = api.post(f"{M}/categories/", {"name": "X", "parent_id": leaf.json()["id"]}, format="json", **h)
    assert too_deep.status_code == 400 and "3 levels" in str(too_deep.json())
    dup = api.post(f"{M}/categories/", {"name": "Other", "slug": "tea"}, format="json", **h)
    assert dup.status_code == 400


def test_moving_a_category_checks_cycles_and_depth(api, store_a):
    h = store_a.headers()
    with tenant_context(store_a.tenant):
        a = services.create_category(tenant=store_a.tenant, name="A")
        b = services.create_category(tenant=store_a.tenant, name="B", parent_id=a.pk)
        services.create_category(tenant=store_a.tenant, name="C", parent_id=b.pk)
        other = services.create_category(tenant=store_a.tenant, name="Other")
    cycle = api.patch(f"{M}/categories/{a.pk}/", {"parent_id": str(b.pk)}, format="json", **h)
    assert cycle.status_code == 400 and "inside itself" in str(cycle.json())
    deep = api.patch(f"{M}/categories/{a.pk}/", {"parent_id": str(other.pk)}, format="json", **h)
    assert deep.status_code == 400  # A has 3 levels under it already
    moved = api.patch(f"{M}/categories/{b.pk}/", {"parent_id": None, "name": "B2"}, format="json", **h)
    assert moved.json()["parent_id"] is None and moved.json()["name"] == "B2"


def test_reorder_categories(api, store_a):
    h = store_a.headers()
    ids = [api.post(f"{M}/categories/", {"name": n}, format="json", **h).json()["id"] for n in "XYZ"]
    wrong = api.post(f"{M}/categories/reorder/", {"ids": ids[:2]}, format="json", **h)
    assert wrong.status_code == 400
    assert api.post(f"{M}/categories/reorder/", {"ids": ids[::-1]}, format="json", **h).status_code == 204
    assert [c["name"] for c in api.get(f"{M}/categories/", **h).json()] == ["Z", "Y", "X"]


def test_category_delete_rules(api, store_a):
    h = store_a.headers()
    with tenant_context(store_a.tenant):
        parent = services.create_category(tenant=store_a.tenant, name="P")
        child = services.create_category(tenant=store_a.tenant, name="C", parent_id=parent.pk)
    product = _product(api, store_a, category_id=str(child.pk)).json()
    blocked = api.delete(f"{M}/categories/{parent.pk}/", **h)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "category_has_children"
    assert api.delete(f"{M}/categories/{child.pk}/", **h).status_code == 204
    assert api.get(f"{M}/products/{product['id']}/", **h).json()["category_id"] is None


# --- FR-CAT-02/03 products and variants ----------------------------------------------------


def test_create_product_with_default_variant_and_sanitised_description(api, store_a):
    resp = _product(
        api,
        store_a,
        description='<p onclick="x()">Fresh <script>alert(1)</script><a href="javascript:x">bad</a> '
        '<a href="https://tea.np">ok</a></p>',
        seo={"title": "Ilam tea"},
    )
    assert resp.status_code == 201
    body = resp.json()
    assert (body["slug"], body["status"], body["version"]) == ("tea", "draft", 1)
    assert "script" not in body["description"] and "onclick" not in body["description"]
    assert "javascript" not in body["description"] and 'href="https://tea.np"' in body["description"]
    [variant] = body["variants"]
    assert variant["is_default"] and variant["price"] == {
        "amount": 125000,
        "currency": "NPR",
        "formatted": "Rs. 1,250.00",
    }
    assert variant["compare_at_price"] is None
    assert body["seo"] == {"title": "Ilam tea", "description": ""}


def test_variants_must_match_the_product_options(api, store_a):
    options = [{"name": "Size", "values": ["S", "M"]}, {"name": "Color", "values": ["Red"]}]
    ok = _product(
        api,
        store_a,
        options=options,
        variants=[
            {"sku": "TS-S", "price": 100, "options": {"Size": "S", "Color": "Red"}},
            {"sku": "TS-M", "price": 120, "options": {"Size": "M", "Color": "Red"}},
        ],
    )
    assert ok.status_code == 201 and len(ok.json()["variants"]) == 2
    pid = ok.json()["id"]
    url, h = f"{M}/products/{pid}/variants/", store_a.headers()
    cases = [
        ({"sku": "X1", "price": 1, "options": {"Size": "XL", "Color": "Red"}}, "not a value"),
        ({"sku": "X2", "price": 1, "options": {"Size": "S"}}, "exactly one value"),
        ({"sku": "X3", "price": 1, "options": {"Size": "S", "Color": "Red"}}, "already has these options"),
        ({"sku": "TS-S", "price": 1, "options": {"Size": "M", "Color": "Red"}}, "SKU is already used"),
        (
            {"sku": "X4", "price": 100, "compare_at_price": 100, "options": {"Size": "S", "Color": "Red"}},
            "higher",
        ),
    ]
    for body, message in cases:
        resp = api.post(url, body, format="json", **h)
        assert resp.status_code == 400 and message in str(resp.json()), (body, resp.json())
    too_many = _product(api, store_a, name="X", options=[{"name": "A", "values": list("abcd")}] * 4)
    assert too_many.status_code == 400


def test_variant_cap_is_100(store_a):
    values = [str(i) for i in range(101)]
    with tenant_context(store_a.tenant):
        product = services.create_product(
            tenant=store_a.tenant,
            actor=None,
            name="Big",
            options=[{"name": "N", "values": values}],
            variants=[{"sku": f"B{i}", "price": 1, "options": {"N": str(i)}} for i in range(100)],
        )
        with pytest.raises(Exception, match="at most 100 variants"):
            services.add_variant(product=product, data={"sku": "B100", "price": 1, "options": {"N": "100"}})


def test_variant_edits_default_and_last_variant(api, store_a):
    h = store_a.headers()
    product = _product(api, store_a, variants=[{"sku": "A", "price": 100}]).json()
    url = f"{M}/products/{product['id']}/variants/"
    [only] = product["variants"]
    assert api.delete(f"{url}{only['id']}/", **h).json()["error"]["code"] == "last_variant"
    # a second variant needs distinct options, so give the product an option type first
    api.patch(f"{M}/products/{product['id']}/", {"version": 1, "options": []}, format="json", **h)
    Product.all_tenants.filter(pk=product["id"]).update(options=[{"name": "Size", "values": ["S", "M"]}])
    ProductVariant.all_tenants.filter(pk=only["id"]).update(options={"Size": "S"})
    second = api.post(url, {"sku": "B", "price": 200, "options": {"Size": "M"}}, format="json", **h).json()
    b = next(v for v in second["variants"] if v["sku"] == "B")
    assert b["is_default"] is False
    after = api.patch(f"{url}{b['id']}/", {"is_default": True, "price": 250}, format="json", **h).json()
    assert [v["sku"] for v in after["variants"] if v["is_default"]] == ["B"]
    assert AuditLog.objects.get(action="catalog.price_changed").changes["price"] == [200, 250]
    assert api.delete(f"{url}{b['id']}/", **h).status_code == 204
    final = api.get(f"{M}/products/{product['id']}/", **h).json()["variants"]
    assert [(v["sku"], v["is_default"]) for v in final] == [("A", True)]


def test_optimistic_concurrency_on_products(api, store_a):
    h = store_a.headers()
    pid = _product(api, store_a).json()["id"]
    first = api.patch(f"{M}/products/{pid}/", {"version": 1, "name": "Tea 2"}, format="json", **h)
    assert first.status_code == 200 and first.json()["version"] == 2
    stale = api.patch(f"{M}/products/{pid}/", {"version": 1, "name": "Lost"}, format="json", **h)
    assert stale.status_code == 409 and stale.json()["error"]["details"] == {"current_version": 2}
    missing = api.patch(f"{M}/products/{pid}/", {"name": "No version"}, format="json", **h)
    assert missing.status_code == 400


def test_option_change_cannot_orphan_variants(api, store_a):
    product = _product(
        api,
        store_a,
        options=[{"name": "Size", "values": ["S"]}],
        variants=[{"sku": "S1", "price": 1, "options": {"Size": "S"}}],
    ).json()
    resp = api.patch(
        f"{M}/products/{product['id']}/",
        {"version": 1, "options": [{"name": "Size", "values": ["M"]}]},
        format="json",
        **store_a.headers(),
    )
    assert resp.status_code == 400 and "S1" in str(resp.json())


def test_first_active_product_completes_onboarding_step(api, store_a):
    h = store_a.headers()
    pid = _product(api, store_a).json()["id"]
    steps = lambda: {s["key"]: s["done"] for s in api.get(f"{M}/onboarding/", **h).json()["steps"]}  # noqa: E731
    assert steps()["first_product"] is False  # a draft isn't enough (confirmed rule)
    api.patch(f"{M}/products/{pid}/", {"version": 1, "status": "active"}, format="json", **h)
    assert steps()["first_product"] is True
    assert AuditLog.objects.filter(action="catalog.product_status_changed").exists()


def test_product_limit_counts_drafts_and_active_not_archived(api, store_a):
    _limits(store_a, products=1)
    h = store_a.headers()
    pid = _product(api, store_a).json()["id"]
    full = _product(api, store_a, name="Second")
    assert full.status_code == 402 and full.json()["error"]["details"]["resource"] == "products"
    api.patch(f"{M}/products/{pid}/", {"version": 1, "status": "archived"}, format="json", **h)
    assert _product(api, store_a, name="Second").status_code == 201  # archiving freed the slot
    back = api.patch(f"{M}/products/{pid}/", {"version": 2, "status": "draft"}, format="json", **h)
    assert back.status_code == 402  # un-archiving needs a slot again


def test_only_drafts_can_be_deleted(api, store_a, storage, django_capture_on_commit_callbacks):
    h = store_a.headers()
    draft = _product(api, store_a).json()
    with tenant_context(store_a.tenant):
        image = ProductImage.objects.create(
            product_id=draft["id"], storage_key="k", sizes={"200": "k/w200.webp"}
        )
    storage.put("k/original", b"x", content_type="image/png")
    storage.put("k/w200.webp", b"x", content_type="image/webp")
    live = _product(api, store_a, name="Live", status="active").json()
    resp = api.delete(f"{M}/products/{live['id']}/", **h)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "archive_instead"
    with django_capture_on_commit_callbacks(execute=True):
        assert api.delete(f"{M}/products/{draft['id']}/", **h).status_code == 204
    assert not ProductImage.all_tenants.filter(pk=image.pk).exists()
    assert storage.objects == {}  # files are deleted after commit


def test_product_list_filters_and_has_no_n_plus_one(api, store_a, django_assert_max_num_queries):
    h = store_a.headers()
    for i in range(6):
        _product(api, store_a, name=f"Item {i}", status="active" if i % 2 else "draft")
    _product(api, store_a, name="Momo masala", variants=[{"sku": "MM-500", "price": 1}])
    with django_assert_max_num_queries(12):  # constant, not per product
        page = api.get(f"{M}/products/?page_size=5", **h).json()
    assert len(page["results"]) == 5 and page["next"]
    assert len(api.get(f"{M}/products/?status=active", **h).json()["results"]) == 3
    assert [p["name"] for p in api.get(f"{M}/products/?q=momo", **h).json()["results"]] == ["Momo masala"]
    assert [p["name"] for p in api.get(f"{M}/products/?q=mm-500", **h).json()["results"]] == ["Momo masala"]


def test_staff_can_view_but_not_edit_the_catalog(api, store_a):
    m = MembershipFactory(tenant=store_a.tenant, role=Role.objects.get(key="staff"))
    h = {
        "HTTP_AUTHORIZATION": f"Bearer {issue_session(user=m.user).access}",
        "HTTP_X_TENANT_ID": str(store_a.tenant.pk),
    }
    assert api.get(f"{M}/products/", **h).status_code == 200
    resp = api.post(
        f"{M}/products/", {"name": "X", "variants": [{"sku": "X", "price": 1}]}, format="json", **h
    )
    assert resp.status_code == 403
    assert api.post(f"{M}/products/export/", **h).status_code == 202  # export is a read
    assert api.post(f"{M}/products/import/", {}, **h).status_code == 403


# --- FR-CAT-04 images ----------------------------------------------------------------------


def _upload(api, ctx, pid, storage, data, content_type="image/jpeg"):
    ticket = api.post(
        f"{M}/products/{pid}/images/upload-url/",
        {"content_type": content_type, "size": len(data)},
        format="json",
        **ctx.headers(),
    ).json()
    storage.put(f"{ticket['key']}/original", data, content_type=content_type)  # the browser's upload
    return ticket["key"]


def test_upload_url_validates_type_and_size(api, store_a):
    pid = _product(api, store_a).json()["id"]
    url = f"{M}/products/{pid}/images/upload-url/"
    assert (
        api.post(
            url, {"content_type": "image/gif", "size": 10}, format="json", **store_a.headers()
        ).status_code
        == 400
    )
    big = api.post(
        url, {"content_type": "image/png", "size": 5 * 1024 * 1024 + 1}, format="json", **store_a.headers()
    )
    assert big.status_code == 400
    ok = api.post(url, {"content_type": "image/png", "size": 10}, format="json", **store_a.headers()).json()
    assert ok["key"].startswith(f"tenants/{store_a.tenant.pk}/products/{pid}/")
    assert ok["upload"]["fields"]["Content-Type"] == "image/png" and ok["expires_in"] == 900


def test_image_pipeline_makes_three_webp_sizes(api, store_a, storage, django_capture_on_commit_callbacks):
    pid = _product(api, store_a).json()["id"]
    key = _upload(api, store_a, pid, storage, _jpeg(1600, 800))
    with django_capture_on_commit_callbacks(execute=True):
        resp = api.post(
            f"{M}/products/{pid}/images/", {"key": key, "alt": "Front"}, format="json", **store_a.headers()
        )
    assert resp.status_code == 201
    [image] = api.get(f"{M}/products/{pid}/", **store_a.headers()).json()["images"]
    assert image["status"] == "ready" and (image["width"], image["height"]) == (1600, 800)
    assert set(image["urls"]) == {"200", "600", "1200"} and image["urls"]["600"].endswith("/w600.webp")
    for width in (200, 600, 1200):
        with Image.open(io.BytesIO(storage.read(f"{key}/w{width}.webp"))) as out:
            assert (out.format, out.size) == ("WEBP", (width, width // 2))
    stored = ProductImage.all_tenants.get(pk=image["id"]).bytes
    assert stored == sum(len(storage.read(k)) for k in storage.objects)  # original + 3 sizes


def test_small_images_are_not_upscaled(api, store_a, storage, django_capture_on_commit_callbacks):
    pid = _product(api, store_a).json()["id"]
    key = _upload(api, store_a, pid, storage, _jpeg(150, 100, "PNG"), "image/png")
    with django_capture_on_commit_callbacks(execute=True):
        api.post(f"{M}/products/{pid}/images/", {"key": key}, format="json", **store_a.headers())
    with Image.open(io.BytesIO(storage.read(f"{key}/w200.webp"))) as out:
        assert out.size == (150, 100)
    with Image.open(io.BytesIO(storage.read(f"{key}/w1200.webp"))) as out:
        assert out.size == (150, 100)


def test_fake_image_is_rejected_by_its_bytes(api, store_a, storage, django_capture_on_commit_callbacks):
    pid = _product(api, store_a).json()["id"]
    key = _upload(api, store_a, pid, storage, b"<?php echo 'not an image'; ?>")
    with django_capture_on_commit_callbacks(execute=True):
        api.post(f"{M}/products/{pid}/images/", {"key": key}, format="json", **store_a.headers())
    [image] = api.get(f"{M}/products/{pid}/", **store_a.headers()).json()["images"]
    assert image["status"] == "failed" and image["urls"] == {}
    assert storage.objects == {}  # the bad upload is deleted


def test_image_keys_must_be_ours_and_uploaded(api, store_a, store_b, storage):
    pid = _product(api, store_a).json()["id"]
    other = _product(api, store_b).json()["id"]
    h = store_a.headers()
    b_key = _upload(api, store_b, other, storage, _jpeg(10, 10))
    stolen = api.post(f"{M}/products/{pid}/images/", {"key": b_key}, format="json", **h)
    assert stolen.status_code == 400 and "Unknown upload" in str(stolen.json())
    ticket = api.post(
        f"{M}/products/{pid}/images/upload-url/", {"content_type": "image/png", "size": 9}, format="json", **h
    ).json()
    missing = api.post(f"{M}/products/{pid}/images/", {"key": ticket["key"]}, format="json", **h)
    assert missing.status_code == 400 and "Upload the file first" in str(missing.json())
    key = _upload(api, store_a, pid, storage, _jpeg(10, 10))
    assert api.post(f"{M}/products/{pid}/images/", {"key": key}, format="json", **h).status_code == 201
    assert api.post(f"{M}/products/{pid}/images/", {"key": key}, format="json", **h).status_code == 400


def test_image_and_storage_limits(api, store_a, storage):
    pid = _product(api, store_a).json()["id"]
    h = store_a.headers()
    with tenant_context(store_a.tenant):
        for i in range(10):
            ProductImage.objects.create(product_id=pid, storage_key=f"x{i}")
    full = api.post(
        f"{M}/products/{pid}/images/upload-url/", {"content_type": "image/png", "size": 9}, format="json", **h
    )
    assert full.status_code == 422 and full.json()["error"]["code"] == "image_limit"
    ProductImage.all_tenants.filter(product_id=pid).delete()
    _limits(store_a, storage_mb=1)
    with tenant_context(store_a.tenant):
        ProductImage.objects.create(product_id=pid, storage_key="big", bytes=900 * 1024)
    over = api.post(
        f"{M}/products/{pid}/images/upload-url/", {"content_type": "image/png", "size": 9}, format="json", **h
    )
    assert over.status_code == 402 and over.json()["error"]["details"]["resource"] == "storage_mb"


def test_image_reorder_edit_and_delete(api, store_a, storage, django_capture_on_commit_callbacks):
    pid = _product(api, store_a).json()["id"]
    h = store_a.headers()
    keys = [_upload(api, store_a, pid, storage, _jpeg(10, 10)) for _ in range(2)]
    for key in keys:
        api.post(f"{M}/products/{pid}/images/", {"key": key}, format="json", **h)
    images = api.get(f"{M}/products/{pid}/", **h).json()["images"]
    ids = [i["id"] for i in images][::-1]
    reordered = api.post(f"{M}/products/{pid}/images/reorder/", {"ids": ids}, format="json", **h).json()
    assert [i["id"] for i in reordered["images"]] == ids
    edited = api.patch(f"{M}/products/{pid}/images/{ids[0]}/", {"alt": "Back"}, format="json", **h).json()
    assert edited["images"][0]["alt"] == "Back"
    with django_capture_on_commit_callbacks(execute=True):
        assert api.delete(f"{M}/products/{pid}/images/{ids[0]}/", **h).status_code == 204
    assert f"{keys[1]}/original" not in storage.objects and f"{keys[0]}/original" in storage.objects


# --- FR-CAT-05 CSV -------------------------------------------------------------------------


def _csv(rows, columns=None) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=columns or csv_io.COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def _run_import(api, ctx, data, capture, name="products.csv"):
    file = io.BytesIO(data)
    file.name = name
    with capture(execute=True):
        resp = api.post(f"{M}/products/import/", {"file": file}, format="multipart", **ctx.headers())
    assert resp.status_code == 202, resp.content
    return api.get(f"{M}/products/jobs/{resp.json()['id']}/", **ctx.headers()).json()


def test_csv_import_creates_updates_and_reports_bad_rows(
    api, store_a, storage, django_capture_on_commit_callbacks
):
    _product(api, store_a, name="Old", variants=[{"sku": "OLD-1", "price": 100_00}])
    with tenant_context(store_a.tenant):
        services.create_category(tenant=store_a.tenant, name="Tea")
    rows = [
        {
            "name": "T-shirt",
            "category_slug": "tea",
            "option1_name": "Size",
            "option1_value": "S",
            "sku": "TS-S",
            "price": "500",
        },
        {
            "product_slug": "t-shirt",
            "option1_name": "Size",
            "option1_value": "M",
            "sku": "TS-M",
            "price": "550.50",
        },
        {"sku": "OLD-1", "price": "1,250", "status": "active"},  # update by SKU
        {"name": "No price", "sku": "NP-1"},
        {"name": "Bad", "sku": "BAD-1", "price": "10", "status": "live"},
        {
            "product_slug": "t-shirt",
            "option1_name": "Colour",
            "option1_value": "Red",
            "sku": "TS-R",
            "price": "1",
        },
    ]
    job = _run_import(api, store_a, _csv(rows), django_capture_on_commit_callbacks)
    assert job["status"] == "done"
    assert job["summary"] == {"rows": 6, "created": 2, "updated": 1, "failed": 3}
    with tenant_context(store_a.tenant):
        shirt = Product.objects.get(slug="t-shirt")
        assert shirt.options == [{"name": "Size", "values": ["S", "M"]}] and shirt.category.slug == "tea"
        assert sorted(shirt.variants.values_list("sku", "price")) == [("TS-M", 55050), ("TS-S", 50000)]
        old = ProductVariant.objects.get(sku="OLD-1")
        assert old.price == 125_000 and old.product.status == "active"
    report = list(
        csv.DictReader(
            io.StringIO(storage.read(CatalogJob.all_tenants.get(pk=job["id"]).result_key).decode("utf-8-sig"))
        )
    )
    assert [(r["row"], r["sku"]) for r in report] == [("5", "NP-1"), ("6", "BAD-1"), ("7", "TS-R")]
    assert (
        "New variants need a price" in report[0]["error"]
        and "draft, active or archived" in report[1]["error"]
    )
    assert "options are: Size" in report[2]["error"]
    assert job["result_url"].startswith("http://storage.test/")
    assert AuditLog.objects.filter(action="catalog.price_changed").exists()


def test_csv_import_respects_the_product_limit(api, store_a, django_capture_on_commit_callbacks):
    _limits(store_a, products=1)
    rows = [{"name": "A", "sku": "A1", "price": "1"}, {"name": "B", "sku": "B1", "price": "1"}]
    job = _run_import(api, store_a, _csv(rows), django_capture_on_commit_callbacks)
    assert job["summary"]["created"] == 1 and job["summary"]["failed"] == 1


def test_csv_import_rejects_unusable_files(api, store_a, django_capture_on_commit_callbacks):
    no_columns = _run_import(api, store_a, b"title,cost\nx,1\n", django_capture_on_commit_callbacks)
    assert no_columns["status"] == "failed" and "sku, price" in no_columns["error"]
    latin = _run_import(
        api, store_a, "sku,price,name\nA,1,Caf\xe9\n".encode("latin-1"), django_capture_on_commit_callbacks
    )
    assert latin["status"] == "failed" and "UTF-8" in latin["error"]
    file = io.BytesIO(b"x")
    file.name = "products.xlsx"
    resp = api.post(f"{M}/products/import/", {"file": file}, format="multipart", **store_a.headers())
    assert resp.status_code == 400


def test_csv_export_round_trips(api, store_a, storage, django_capture_on_commit_callbacks):
    _product(
        api,
        store_a,
        name="चिया",  # Nepali text survives (UTF-8 with BOM for Excel)
        options=[{"name": "Size", "values": ["250g"]}],
        variants=[
            {"sku": "CH-250", "price": 45_050, "compare_at_price": 50_000, "options": {"Size": "250g"}}
        ],
    )
    with django_capture_on_commit_callbacks(execute=True):
        job = api.post(f"{M}/products/export/", **store_a.headers()).json()
    data = storage.read(CatalogJob.all_tenants.get(pk=job["id"]).result_key)
    assert data.startswith(b"\xef\xbb\xbf")
    [row] = list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))
    assert (row["name"], row["price"], row["compare_at_price"], row["option1_value"]) == (
        "चिया",
        "450.50",
        "500.00",
        "250g",
    )
    again = _run_import(api, store_a, data, django_capture_on_commit_callbacks)
    assert again["summary"] == {"rows": 1, "created": 0, "updated": 1, "failed": 0}


def test_unique_slug_falls_back_for_non_latin_names(store_a):
    with tenant_context(store_a.tenant):
        first = services.create_category(tenant=store_a.tenant, name="चिया")
        second = services.create_category(tenant=store_a.tenant, name="चिया")
    assert (first.slug, second.slug) == ("item", "item-2")
    assert Category.all_tenants.filter(tenant=store_a.tenant).count() == 2
    assert Tenant.objects.filter(pk=store_a.tenant.pk).exists()
