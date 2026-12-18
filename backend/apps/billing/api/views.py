from typing import cast

from django.db.models import QuerySet
from django.http import HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.tenants.models import Tenant
from core.api.pagination import CursorPagination

from .. import limits, selectors, services
from ..models import COUNT_LIMITS, Subscription, SubscriptionInvoice
from ..pdf import render_invoice_pdf
from . import serializers as s

BILLING = ("settings.billing",)  # owners only; DoD: Staff blocked from billing


def _tenant(request: Request) -> Tenant:
    return cast(Tenant, request.tenant)  # type: ignore[attr-defined]


def _subscription_data(tenant: Tenant, sub: Subscription) -> dict[str, object]:
    used = limits.usage(tenant)
    sub.usage_rows = [  # type: ignore[attr-defined]
        {"resource": r, "current": used[r], "limit": sub.plan.limits.get(r)}
        for r in COUNT_LIMITS
        if r in used
    ]
    return s.SubscriptionSerializer(sub).data


class PlanListView(APIView):
    required_permissions = BILLING

    @extend_schema(responses={200: s.PlanSerializer(many=True)})
    def get(self, request: Request) -> Response:
        return Response(s.PlanSerializer(selectors.public_plans(), many=True).data)


class SubscriptionView(APIView):
    required_permissions = BILLING

    @extend_schema(responses={200: s.SubscriptionSerializer})
    def get(self, request: Request) -> Response:
        tenant = _tenant(request)
        sub = selectors.current_subscription(tenant=tenant)
        if sub is None:
            raise NotFound("This store has no subscription.")
        return Response(_subscription_data(tenant, sub))


class ChangePlanView(APIView):
    required_permissions = BILLING

    @extend_schema(request=s.ChangePlanSerializer, responses={200: s.SubscriptionSerializer})
    def post(self, request: Request) -> Response:
        data = s.ChangePlanSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        tenant = _tenant(request)
        sub = services.change_plan(tenant=tenant, actor=cast(User, request.user), **data.validated_data)
        return Response(_subscription_data(tenant, sub))


class CancelView(APIView):
    """Cancel at period end (no refund for the current period)."""

    required_permissions = BILLING

    @extend_schema(request=None, responses={200: s.SubscriptionSerializer})
    def post(self, request: Request) -> Response:
        tenant = _tenant(request)
        sub = services.set_cancel_at_period_end(tenant=tenant, actor=cast(User, request.user), cancel=True)
        return Response(_subscription_data(tenant, sub))


class ResumeView(APIView):
    """Undo a cancellation before the period ends."""

    required_permissions = BILLING

    @extend_schema(request=None, responses={200: s.SubscriptionSerializer})
    def post(self, request: Request) -> Response:
        tenant = _tenant(request)
        sub = services.set_cancel_at_period_end(tenant=tenant, actor=cast(User, request.user), cancel=False)
        return Response(_subscription_data(tenant, sub))


class InvoiceListView(ListAPIView[SubscriptionInvoice]):
    required_permissions = BILLING
    serializer_class = s.InvoiceSerializer
    pagination_class = CursorPagination

    def get_queryset(self) -> QuerySet[SubscriptionInvoice]:
        return selectors.invoices(tenant=_tenant(self.request))


def _invoice(request: Request, pk: str) -> SubscriptionInvoice:
    invoice = selectors.invoices(tenant=_tenant(request)).filter(pk=pk).first()
    if invoice is None:
        raise NotFound()
    return invoice


class InvoiceDetailView(APIView):
    required_permissions = BILLING

    @extend_schema(responses={200: s.InvoiceSerializer})
    def get(self, request: Request, pk: str) -> Response:
        return Response(s.InvoiceSerializer(_invoice(request, pk)).data)


class InvoicePdfView(APIView):
    required_permissions = BILLING

    @extend_schema(responses={(200, "application/pdf"): OpenApiTypes.BINARY})
    def get(self, request: Request, pk: str) -> HttpResponse:
        invoice = _invoice(request, pk)
        response = HttpResponse(render_invoice_pdf(invoice), content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{invoice.number}.pdf"'
        return response
