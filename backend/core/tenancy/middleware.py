"""Resolves the tenant before any view runs (PRD §4.1).

- /api/v1/merchant/: X-Tenant-ID header + an active membership of the JWT user, else 403.
                     The membership (with its role) is put on request.membership for HasPermission.
- /api/v1/store/:    Host header (subdomain or verified custom domain), else 404.
- everything else:   no tenant (auth, platform, health, admin).
"""

import uuid
from collections.abc import Callable

from django.http import HttpRequest, HttpResponse
from rest_framework.exceptions import APIException
from rest_framework_simplejwt.authentication import JWTAuthentication

from core.api.exceptions import error_response

from .context import tenant_context
from .resolver import tenant_id_for_host

MERCHANT_PREFIX = "/api/v1/merchant/"
BILLING_PREFIX = "/api/v1/merchant/billing/"  # stays writable so a locked store can pay
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
READ_ONLY = {
    "subscription_expired": ("Your subscription has expired. Pay the open invoice to make changes.", 402),
    "subscription_cancelled": ("Your subscription has ended. Choose a plan in Billing to make changes.", 402),
    "store_suspended": ("This store is suspended.", 403),
}
STORE_PREFIX = "/api/v1/store/"


class TenantMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        from apps.tenants.models import Tenant, TenantMembership

        request.tenant = None  # type: ignore[attr-defined]
        if request.path.startswith(MERCHANT_PREFIX):
            try:
                tenant_id = uuid.UUID(request.headers.get("X-Tenant-ID", ""))
            except ValueError:
                return error_response(request, "tenant_required", "X-Tenant-ID header is required.", 400)
            try:
                auth = JWTAuthentication().authenticate(request)  # type: ignore[arg-type]
            except APIException as exc:
                return error_response(request, "not_authenticated", str(exc.detail), 401)
            if auth is None:
                return error_response(request, "not_authenticated", "Authentication required.", 401)
            user, token = auth
            if token.get("typ") != "user":
                return error_response(request, "not_authenticated", "Platform user token required.", 401)
            tenant = Tenant.objects.filter(pk=tenant_id).first()
            if tenant is None:
                return error_response(request, "tenant_forbidden", "No access to this store.", 403)
            with tenant_context(tenant):
                membership = (
                    TenantMembership.objects.select_related("role")
                    .filter(user=user, status=TenantMembership.Status.ACTIVE)
                    .first()
                )
                if membership is None:
                    return error_response(request, "tenant_forbidden", "No access to this store.", 403)
                if request.method not in SAFE_METHODS and not request.path.startswith(BILLING_PREFIX):
                    # FR-BIL-04 / FR-TEN-05: the dashboard turns read-only.
                    from apps.billing.selectors import read_only_reason

                    if reason := read_only_reason(tenant=tenant):
                        message, status_code = READ_ONLY[reason]
                        return error_response(request, reason, message, status_code)
                request.tenant = tenant  # type: ignore[attr-defined]
                request.membership = membership  # type: ignore[attr-defined]
                return self.get_response(request)

        if request.path.startswith(STORE_PREFIX):
            tenant_id_str = tenant_id_for_host(request.get_host())
            tenant = Tenant.objects.filter(pk=tenant_id_str).first() if tenant_id_str else None
            if tenant is None:
                return error_response(request, "store_not_found", "Store not found.", 404)
            with tenant_context(tenant):
                request.tenant = tenant  # type: ignore[attr-defined]
                return self.get_response(request)

        return self.get_response(request)
