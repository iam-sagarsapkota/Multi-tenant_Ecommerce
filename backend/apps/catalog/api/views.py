from typing import Any, cast
from uuid import UUID

from django.db import transaction
from django.db.models import Q, QuerySet
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.generics import ListAPIView
from rest_framework.parsers import MultiPartParser
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.tenants.models import Tenant
from core.api.pagination import CursorPagination
from core.permissions import read_write

from .. import csv_io, selectors, services
from ..models import Product
from . import serializers as s

CATALOG = read_write("catalog.view", "catalog.edit")


def _tenant(request: Request) -> Tenant:
    return cast(Tenant, request.tenant)  # type: ignore[attr-defined]  # TenantMiddleware


def _actor(request: Request) -> User:
    return cast(User, request.user)


def _valid(serializer_class: Any, request: Request) -> dict[str, Any]:
    data = serializer_class(data=request.data)
    data.is_valid(raise_exception=True)
    return cast(dict[str, Any], data.validated_data)


def _product_response(request: Request, pk: Any, code: int = status.HTTP_200_OK) -> Response:
    product = selectors.products(_tenant(request)).filter(pk=pk).first()
    if product is None:
        raise services.not_found("Product")
    return Response(s.ProductSerializer(product).data, status=code)


# --- categories (FR-CAT-01) ----------------------------------------------------------------


class CategoryListView(APIView):
    required_permissions = CATALOG

    @extend_schema(responses={200: s.CategorySerializer(many=True)})
    def get(self, request: Request) -> Response:
        """The whole tree as a flat list (parent_id links), in display order."""
        return Response(s.CategorySerializer(selectors.categories(_tenant(request)), many=True).data)

    @extend_schema(request=s.CategoryInputSerializer, responses={201: s.CategorySerializer})
    def post(self, request: Request) -> Response:
        category = services.create_category(
            tenant=_tenant(request), **_valid(s.CategoryInputSerializer, request)
        )
        return Response(s.CategorySerializer(category).data, status=status.HTTP_201_CREATED)


class CategoryDetailView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.CategoryInputSerializer(partial=True), responses={200: s.CategorySerializer})
    def patch(self, request: Request, pk: UUID) -> Response:
        data = s.CategoryInputSerializer(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        category = services.update_category(tenant=_tenant(request), category_id=pk, **data.validated_data)
        return Response(s.CategorySerializer(category).data)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID) -> Response:
        """Blocked while it has subcategories; its products become uncategorised."""
        services.delete_category(tenant=_tenant(request), category_id=pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class CategoryReorderView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.ReorderSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        services.reorder_categories(tenant=_tenant(request), **_valid(s.ReorderSerializer, request))
        return Response(status=status.HTTP_204_NO_CONTENT)


# --- products (FR-CAT-02/03) ---------------------------------------------------------------


class ProductListView(ListAPIView[Product]):
    required_permissions = CATALOG
    serializer_class = s.ProductSerializer
    pagination_class = CursorPagination

    @extend_schema(
        parameters=[
            OpenApiParameter("status", str, enum=Product.Status.values),
            OpenApiParameter("category_id", UUID),
            OpenApiParameter("q", str, description="Name contains, or exact SKU."),
        ]
    )
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)

    def get_queryset(self) -> QuerySet[Product]:
        params = self.request.query_params
        products = selectors.products(_tenant(self.request))
        if state := params.get("status"):
            products = products.filter(status=state)
        if category := params.get("category_id"):
            products = products.filter(category_id=category)
        if q := params.get("q", "").strip():
            products = products.filter(Q(name__icontains=q) | Q(variants__sku__iexact=q)).distinct()
        return products

    @extend_schema(request=s.ProductCreateSerializer, responses={201: s.ProductSerializer})
    def post(self, request: Request) -> Response:
        product = services.create_product(
            tenant=_tenant(request), actor=_actor(request), **_valid(s.ProductCreateSerializer, request)
        )
        return _product_response(request, product.pk, status.HTTP_201_CREATED)


class ProductDetailView(APIView):
    required_permissions = CATALOG

    @extend_schema(responses={200: s.ProductSerializer})
    def get(self, request: Request, pk: UUID) -> Response:
        return _product_response(request, pk)

    @extend_schema(request=s.ProductUpdateSerializer, responses={200: s.ProductSerializer})
    def patch(self, request: Request, pk: UUID) -> Response:
        services.update_product(
            tenant=_tenant(request),
            actor=_actor(request),
            product_id=pk,
            **_valid(s.ProductUpdateSerializer, request),
        )
        return _product_response(request, pk)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID) -> Response:
        """Drafts only; archive anything else (409 archive_instead)."""
        services.delete_product(tenant=_tenant(request), actor=_actor(request), product_id=pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class VariantListView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.VariantInputSerializer, responses={201: s.ProductSerializer})
    def post(self, request: Request, pk: UUID) -> Response:
        data = _valid(s.VariantInputSerializer, request)
        with transaction.atomic():
            services.add_variant(product=services.product_for_update(_tenant(request), pk), data=data)
        return _product_response(request, pk, status.HTTP_201_CREATED)


class VariantDetailView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.VariantUpdateSerializer(partial=True), responses={200: s.ProductSerializer})
    def patch(self, request: Request, pk: UUID, variant_id: UUID) -> Response:
        data = s.VariantUpdateSerializer(data=request.data, partial=True)
        data.is_valid(raise_exception=True)
        with transaction.atomic():
            product = services.product_for_update(_tenant(request), pk)
            services.update_variant(
                product=product, variant_id=variant_id, actor=_actor(request), data=dict(data.validated_data)
            )
        return _product_response(request, pk)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID, variant_id: UUID) -> Response:
        with transaction.atomic():
            services.delete_variant(
                product=services.product_for_update(_tenant(request), pk), variant_id=variant_id
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


# --- images (FR-CAT-04) --------------------------------------------------------------------


class ImageUploadUrlView(APIView):
    """Step 1 of an image upload: get a presigned POST, then upload the file straight to storage."""

    required_permissions = CATALOG

    @extend_schema(request=s.UploadRequestSerializer, responses={200: s.UploadTicketSerializer})
    def post(self, request: Request, pk: UUID) -> Response:
        ticket = services.request_image_upload(
            tenant=_tenant(request), product_id=pk, **_valid(s.UploadRequestSerializer, request)
        )
        return Response(ticket)


class ImageListView(APIView):
    """Step 2: attach the uploaded file. It shows status=processing until the resizes exist."""

    required_permissions = CATALOG

    @extend_schema(request=s.ImageCreateSerializer, responses={201: s.ProductSerializer})
    def post(self, request: Request, pk: UUID) -> Response:
        services.add_image(tenant=_tenant(request), product_id=pk, **_valid(s.ImageCreateSerializer, request))
        return _product_response(request, pk, status.HTTP_201_CREATED)


class ImageReorderView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.ImageReorderSerializer, responses={200: s.ProductSerializer})
    def post(self, request: Request, pk: UUID) -> Response:
        ids = _valid(s.ImageReorderSerializer, request)["ids"]
        with transaction.atomic():
            services.reorder_images(product=services.product_for_update(_tenant(request), pk), ids=ids)
        return _product_response(request, pk)


class ImageDetailView(APIView):
    required_permissions = CATALOG

    @extend_schema(request=s.ImageUpdateSerializer, responses={200: s.ProductSerializer})
    def patch(self, request: Request, pk: UUID, image_id: UUID) -> Response:
        data = _valid(s.ImageUpdateSerializer, request)
        with transaction.atomic():
            product = services.product_for_update(_tenant(request), pk)
            services.update_image(product=product, image_id=image_id, data=data)
        return _product_response(request, pk)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID, image_id: UUID) -> Response:
        with transaction.atomic():
            services.delete_image(
                product=services.product_for_update(_tenant(request), pk), image_id=image_id
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


# --- CSV import / export (FR-CAT-05) -------------------------------------------------------


class ProductImportView(APIView):
    required_permissions = {"POST": ("catalog.edit",)}
    parser_classes = [MultiPartParser]

    @extend_schema(
        request={"multipart/form-data": s.ImportUploadSerializer}, responses={202: s.JobSerializer}
    )
    def post(self, request: Request) -> Response:
        """Runs in the background; poll the job for the result and the error report."""
        job = csv_io.start_import(
            tenant=_tenant(request),
            actor=_actor(request),
            file=_valid(s.ImportUploadSerializer, request)["file"],
        )
        return Response(s.JobSerializer(job).data, status=status.HTTP_202_ACCEPTED)


class ProductExportView(APIView):
    required_permissions = {"POST": ("catalog.view",)}

    @extend_schema(request=None, responses={202: s.JobSerializer})
    def post(self, request: Request) -> Response:
        job = csv_io.start_export(tenant=_tenant(request), actor=_actor(request))
        return Response(s.JobSerializer(job).data, status=status.HTTP_202_ACCEPTED)


class JobDetailView(APIView):
    required_permissions = {"GET": ("catalog.view",)}

    @extend_schema(responses={200: s.JobSerializer})
    def get(self, request: Request, pk: UUID) -> Response:
        job = selectors.jobs(_tenant(request)).filter(pk=pk).first()
        if job is None:
            raise services.not_found("Job")
        return Response(s.JobSerializer(job).data)
