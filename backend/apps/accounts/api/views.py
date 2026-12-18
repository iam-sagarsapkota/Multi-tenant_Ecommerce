import secrets
from typing import cast

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle
from rest_framework.views import APIView

from .. import services
from ..models import User
from . import serializers as s

REFRESH_COOKIE = "refresh_token"
CSRF_COOKIE = "refresh_csrf"
CSRF_HEADER = "X-Refresh-CSRF"
REFRESH_COOKIE_PATH = "/api/v1/auth/"


def _client_ip(request: Request) -> str:
    # DRF's ident honours NUM_PROXIES, so X-Forwarded-For is only trusted behind nginx.
    return BaseThrottle().get_ident(request)


def session_response(session: services.Session, status_code: int = 200) -> Response:
    """FR-AUTH-04: access token in the body (kept in memory), refresh token in an HttpOnly cookie."""
    response = Response(
        {"access": session.access, "user": s.UserSerializer(session.user).data}, status=status_code
    )
    lifetime = int(settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"].total_seconds())
    secure = settings.AUTH_COOKIE_SECURE
    response.set_cookie(
        REFRESH_COOKIE,
        session.refresh,
        max_age=lifetime,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=secure,
        samesite="Lax",
    )
    # Double-submit CSRF token for /refresh/: readable by our JS, echoed in a header.
    response.set_cookie(
        CSRF_COOKIE,
        secrets.token_urlsafe(32),
        max_age=lifetime,
        path="/",
        httponly=False,
        secure=secure,
        samesite="Lax",
    )
    return response


class AuthView(APIView):
    permission_classes = [AllowAny]
    throttle_scope = "auth"


class RegisterView(AuthView):
    @extend_schema(request=s.RegisterSerializer, responses={201: s.UserSerializer})
    def post(self, request: Request) -> Response:
        data = s.RegisterSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = services.register_user(**data.validated_data)
        return Response(s.UserSerializer(user).data, status=status.HTTP_201_CREATED)


class VerifyEmailView(AuthView):
    @extend_schema(request=s.TokenSerializer, responses={200: s.UserSerializer})
    def post(self, request: Request) -> Response:
        data = s.TokenSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        user = services.verify_email(token=data.validated_data["token"])
        return Response(s.UserSerializer(user).data)


class ResendVerificationView(AuthView):
    permission_classes = [IsAuthenticated]

    @extend_schema(request=None, responses={202: None})
    def post(self, request: Request) -> Response:
        user = cast(User, request.user)  # IsAuthenticated guarantees a real user
        if user.email_verified_at is None:
            services.send_verification_email(user=user)
        return Response(status=status.HTTP_202_ACCEPTED)


class LoginView(AuthView):
    @extend_schema(request=s.LoginSerializer, responses={200: s.AccessTokenSerializer})
    def post(self, request: Request) -> Response:
        data = s.LoginSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        session = services.login(
            **data.validated_data, ip=_client_ip(request), user_agent=request.headers.get("User-Agent", "")
        )
        return session_response(session)


class RefreshView(AuthView):
    @extend_schema(request=None, responses={200: s.AccessTokenSerializer})
    def post(self, request: Request) -> Response:
        cookie = request.COOKIES.get(CSRF_COOKIE)
        if not cookie or not secrets.compare_digest(cookie, request.headers.get(CSRF_HEADER, "")):
            raise PermissionDenied("Missing or invalid CSRF token.", code="csrf_failed")
        session = services.rotate_refresh_token(raw=request.COOKIES.get(REFRESH_COOKIE, ""))
        return session_response(session)


class LogoutView(AuthView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request: Request) -> Response:
        services.logout(raw=request.COOKIES.get(REFRESH_COOKIE))
        response = Response(status=status.HTTP_204_NO_CONTENT)
        response.delete_cookie(REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
        response.delete_cookie(CSRF_COOKIE, path="/")
        return response


class PasswordResetView(AuthView):
    @extend_schema(request=s.EmailSerializer, responses={202: None})
    def post(self, request: Request) -> Response:
        data = s.EmailSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.request_password_reset(email=data.validated_data["email"])
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetConfirmView(AuthView):
    @extend_schema(request=s.PasswordResetConfirmSerializer, responses={204: None})
    def post(self, request: Request) -> Response:
        data = s.PasswordResetConfirmSerializer(data=request.data)
        data.is_valid(raise_exception=True)
        services.confirm_password_reset(**data.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


class MeView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: s.UserSerializer})
    def get(self, request: Request) -> Response:
        return Response(s.UserSerializer(cast(User, request.user)).data)
