"""Plan limits (FR-BIL-06). Modules that own a limited resource register a usage counter;
services call check_limit() before creating one."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from rest_framework import status

from core.api.exceptions import ApiError

from .models import COUNT_LIMITS, FEATURE_LIMITS, Subscription

if TYPE_CHECKING:
    from apps.tenants.models import Tenant

_counters: dict[str, Callable[[Tenant], int]] = {}


def register_usage(resource: str, counter: Callable[[Tenant], int]) -> None:
    """Called from an AppConfig.ready(): e.g. register_usage("products", count_products)."""
    if resource not in COUNT_LIMITS:
        raise ValueError(f"{resource!r} is not a plan limit")
    _counters[resource] = counter


def plan_limits(tenant: Tenant) -> dict[str, Any]:
    sub = Subscription.objects.select_related("plan").filter(tenant=tenant).first()
    if sub is None:
        raise ApiError(
            "no_subscription", "This store has no subscription.", status_code=status.HTTP_402_PAYMENT_REQUIRED
        )
    return sub.plan.limits


def usage(tenant: Tenant) -> dict[str, int]:
    return {resource: counter(tenant) for resource, counter in _counters.items()}


def check_limit(*, tenant: Tenant, resource: str, adding: int = 1) -> None:
    """Raise plan_limit_reached (402) if adding `adding` more of `resource` would exceed the plan.

    Feature limits (custom_domain, custom_roles) only check the flag.
    """
    limits = plan_limits(tenant)
    if resource in FEATURE_LIMITS:
        if not limits.get(resource):
            raise ApiError(
                "plan_limit_reached",
                "Your plan does not include this feature.",
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                details={"feature": resource},
            )
        return
    if resource not in _counters:
        raise LookupError(f"no usage counter registered for {resource!r}")
    limit = limits.get(resource)
    if limit is None:
        return
    current = _counters[resource](tenant)
    if current + adding > limit:
        raise ApiError(
            "plan_limit_reached",
            f"Your plan allows {limit} {resource.replace('_', ' ')}.",
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            details={"resource": resource, "limit": limit, "current": current},
        )
