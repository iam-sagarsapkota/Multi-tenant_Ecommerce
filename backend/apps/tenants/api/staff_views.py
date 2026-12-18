from typing import cast
from uuid import UUID

from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.api.serializers import UserSerializer
from apps.accounts.api.views import session_response
from apps.accounts.models import User
from apps.accounts.services import issue_session
from core.permissions import OWNER_ONLY, PERMISSIONS

from .. import staff
from . import serializers as s
from .views import _tenant

STAFF_MANAGE = ("staff.manage",)


def _actor(request: Request) -> User:
    return cast(User, request.user)


# --- merchant: /api/v1/merchant/staff/ -----------------------------------------------------


class PermissionListView(APIView):
    """Every permission code, for building custom roles (owner-only codes can't be picked)."""

    required_permissions = STAFF_MANAGE

    @extend_schema(responses={200: s.PermissionSerializer(many=True)})
    def get(self, request: Request) -> Response:
        return Response(
            [{"code": c, "description": d, "owner_only": c in OWNER_ONLY} for c, d in PERMISSIONS.items()]
        )


class RoleListView(APIView):
    required_permissions = STAFF_MANAGE

    @extend_schema(responses={200: s.RoleSerializer(many=True)})
    def get(self, request: Request) -> Response:
        return Response(s.RoleSerializer(staff.roles_for(_tenant(request)), many=True).data)

    @extend_schema(request=s.RoleInputSerializer, responses={201: s.RoleSerializer})
    def post(self, request: Request) -> Response:
        data = s.RoleInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        role = staff.create_role(tenant=_tenant(request), actor=_actor(request), **data.validated_data)
        return Response(s.RoleSerializer(role).data, status=status.HTTP_201_CREATED)


class RoleDetailView(APIView):
    """Custom roles only; system roles can't be changed."""

    required_permissions = STAFF_MANAGE

    @extend_schema(request=s.RoleInputSerializer, responses={200: s.RoleSerializer})
    def put(self, request: Request, pk: UUID) -> Response:
        data = s.RoleInputSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        role = staff.update_role(
            tenant=_tenant(request), actor=_actor(request), role_id=pk, **data.validated_data
        )
        return Response(s.RoleSerializer(role).data)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID) -> Response:
        staff.delete_role(tenant=_tenant(request), actor=_actor(request), role_id=pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MemberListView(APIView):
    """Active members and pending invitations."""

    required_permissions = STAFF_MANAGE

    @extend_schema(responses={200: s.MemberSerializer(many=True)})
    def get(self, request: Request) -> Response:
        return Response(s.MemberSerializer(staff.members(_tenant(request)), many=True).data)


class MemberDetailView(APIView):
    required_permissions = STAFF_MANAGE

    @extend_schema(request=s.MemberUpdateSerializer, responses={200: s.MemberSerializer})
    def patch(self, request: Request, pk: UUID) -> Response:
        data = s.MemberUpdateSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        m = staff.change_role(
            tenant=_tenant(request), actor=_actor(request), member_id=pk, **data.validated_data
        )
        return Response(s.MemberSerializer(m).data)

    @extend_schema(responses={204: None})
    def delete(self, request: Request, pk: UUID) -> Response:
        """Remove a member, or revoke a pending invitation."""
        staff.remove_member(tenant=_tenant(request), actor=_actor(request), member_id=pk)
        return Response(status=status.HTTP_204_NO_CONTENT)


class InviteView(APIView):
    """Invite by email; sending again to the same address re-sends with a fresh 72 h link."""

    required_permissions = STAFF_MANAGE

    @extend_schema(request=s.InviteSerializer, responses={201: s.MemberSerializer})
    def post(self, request: Request) -> Response:
        data = s.InviteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        m = staff.invite(tenant=_tenant(request), actor=_actor(request), **data.validated_data)
        return Response(s.MemberSerializer(m).data, status=status.HTTP_201_CREATED)


# --- public: /api/v1/auth/invitations/ (the token says which store) ------------------------


class InvitePreviewView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "invite"

    @extend_schema(request=s.InviteTokenSerializer, responses={200: s.InvitePreviewSerializer})
    def post(self, request: Request) -> Response:
        data = s.InviteTokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(staff.invitation_preview(**data.validated_data))


class InviteAcceptView(APIView):
    """New account: send full_name + password; the response starts a session like sign-up does.
    Existing account: call while logged in as the invited email (else 401 login_required)."""

    permission_classes = [AllowAny]
    throttle_scope = "invite"

    @extend_schema(
        request=s.AcceptInviteSerializer,
        responses={
            200: inline_serializer(
                "InviteAccepted",
                {
                    "access": serializers.CharField(required=False),
                    "user": UserSerializer(),
                    "tenant": s.TenantSerializer(),
                },
            )
        },
    )
    def post(self, request: Request) -> Response:
        data = s.AcceptInviteSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        caller = _actor(request) if request.user.is_authenticated else None
        user, created, tenant = staff.accept_invitation(user=caller, **data.validated_data)
        if created:
            response = session_response(issue_session(user=user), status.HTTP_200_OK)
        else:
            response = Response({"user": UserSerializer(user).data})
        response.data["tenant"] = s.TenantSerializer(tenant).data
        return response
