"""Uniform error body for every API error (PRD §9):
{"error": {"code", "message", "details", "request_id"}}."""

from typing import Any

from django.http import HttpRequest, JsonResponse
from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler


class ApiError(exceptions.APIException):
    """A domain error with its own machine-readable code, e.g. plan_limit_reached (422)."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message, code)
        self.status_code = status_code
        self.details = details or {}


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    response = drf_exception_handler(exc, context)
    if response is None or not isinstance(exc, exceptions.APIException):
        return response  # unhandled -> Django 500

    details: Any = {}
    if isinstance(exc, exceptions.ValidationError):
        code, message, details = "validation_error", "Invalid input.", exc.detail
    else:
        codes = exc.get_codes()
        code, message = (codes if isinstance(codes, str) else exc.default_code), str(exc.detail)
        if isinstance(exc, ApiError):
            details = exc.details
        elif isinstance(exc, exceptions.Throttled) and getattr(exc, "wait", None) is not None:
            details = {"retry_after": int(exc.wait)}  # type: ignore[attr-defined]

    response.data = {
        "error": {
            "code": code,
            "message": message,
            "details": details,
            "request_id": getattr(context.get("request"), "request_id", None),
        }
    }
    return response


def error_response(request: HttpRequest, code: str, message: str, status_code: int) -> JsonResponse:
    """Same error body for code that runs outside DRF (middleware)."""
    body: dict[str, Any] = {
        "code": code,
        "message": message,
        "details": {},
        "request_id": getattr(request, "request_id", None),
    }
    return JsonResponse({"error": body}, status=status_code)
