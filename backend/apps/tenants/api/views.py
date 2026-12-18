from typing import cast

from drf_spectacular.utils import OpenApiParameter, extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.serializers import UserSerializer
from apps.accounts.api.views import session_response
from apps.accounts.models import User
from apps.billing.selectors import can_take_orders

from .. import selectors, services
from ..models import Tenant
from . import serializers as s


def _tenant(request: Request) -> Tenant:
    return cast(Tenant, request.tenant)  # type: ignore[attr-defined]  # set by TenantMiddleware


def _user(request: Request) -> User:
    return cast(User, request.user)


# --- public / platform-user endpoints (/api/v1/auth/) ------------------------------------


class SignupView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "auth"

    @extend_schema(
        request=s.SignupSerializer,
        responses={
            201: inline_serializer(
                "SignupSession",
                {"access": serializers.CharField(), "user": UserSerializer(), "tenant": s.TenantSerializer()},
            )
        },
    )
    def post(self, request: Request) -> Response:
        data = s.SignupSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        session, tenant = services.signup_merchant(**data.validated_data)
        response = session_response(session, status.HTTP_201_CREATED)
        response.data["tenant"] = s.TenantSerializer(tenant).data
        return response


class SlugAvailabilityView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "slug_check"

    @extend_schema(
        parameters=[OpenApiParameter("slug", str, required=True)],
        responses={200: s.SlugAvailabilitySerializer},
    )
    def get(self, request: Request) -> Response:
        slug = request.query_params.get("slug", "").strip().lower()
        problem = services.slug_problem(slug)
        return Response({"slug": slug, "available": problem is None, "reason": problem})


class MyStoresView(APIView):
    @extend_schema(responses={200: s.TenantSerializer(many=True)})
    def get(self, request: Request) -> Response:
        return Response(s.TenantSerializer(selectors.stores_for_user(user=_user(request)), many=True).data)


# --- merchant endpoints (/api/v1/merchant/, tenant from X-Tenant-ID) ----------------------


class CurrentTenantView(APIView):
    """The store selected by X-Tenant-ID, with the caller's role and permission codes."""

    required_permissions = ()  # any member

    @extend_schema(responses={200: s.CurrentTenantSerializer})
    def get(self, request: Request) -> Response:
        context = {"membership": request.membership}  # type: ignore[attr-defined]  # TenantMiddleware
        return Response(s.CurrentTenantSerializer(_tenant(request), context=context).data)


class OnboardingView(APIView):
    required_permissions = ("settings.store",)

    @extend_schema(responses={200: s.OnboardingSerializer})
    def get(self, request: Request) -> Response:
        return Response(services.onboarding_state(tenant=_tenant(request)))


class StoreDetailsView(APIView):
    required_permissions = ("settings.store",)

    @extend_schema(responses={200: s.StoreDetailsSerializer})
    def get(self, request: Request) -> Response:
        return Response(services.store_details(tenant=_tenant(request)))

    @extend_schema(request=s.StoreDetailsSerializer, responses={200: s.StoreDetailsSerializer})
    def put(self, request: Request) -> Response:
        data = s.StoreDetailsSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        details = services.update_store_details(
            tenant=_tenant(request), actor=_user(request), **data.validated_data
        )
        return Response(details)


class PublishView(APIView):
    required_permissions = ("settings.store",)

    @extend_schema(request=None, responses={200: s.TenantSerializer})
    def post(self, request: Request) -> Response:
        tenant = services.publish_store(tenant=_tenant(request), actor=_user(request))
        return Response(s.TenantSerializer(tenant).data)


# --- storefront endpoints (/api/v1/store/, tenant from Host) ------------------------------


class StoreInfoView(APIView):
    """Public store header. `is_open`: published and subscription not expired (FR-BIL-04)."""

    authentication_classes: list[type] = []
    permission_classes = [AllowAny]

    @extend_schema(responses={200: s.StoreInfoSerializer})
    def get(self, request: Request) -> Response:
        tenant = _tenant(request)
        return Response({"name": tenant.name, "slug": tenant.slug, "is_open": can_take_orders(tenant=tenant)})
