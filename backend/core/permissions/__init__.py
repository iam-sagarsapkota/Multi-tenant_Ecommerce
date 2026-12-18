"""RBAC (PRD §8.4): permission codes, the system roles' code sets, and the DRF check.

System role permissions live here, not in the database, so adding a code never needs a data
migration. Custom roles store their codes in `roles.permissions`.
"""

from typing import Any

from rest_framework.permissions import BasePermission
from rest_framework.request import Request

# FR-RBAC-01: codes grouped by module.
PERMISSIONS: dict[str, str] = {
    "catalog.view": "View products and categories",
    "catalog.edit": "Create and edit products and categories",
    "inventory.view": "View stock levels",
    "inventory.adjust": "Adjust stock",
    "orders.view": "View orders",
    "orders.manage": "Process orders and update shipments",
    "orders.refund": "Issue refunds",
    "customers.view": "View customers",
    "customers.edit": "Edit customers",
    "discounts.view": "View coupons and discounts",
    "discounts.edit": "Create and edit coupons and discounts",
    "shipping.manage": "Manage shipping methods and rates",
    "reports.view": "View reports and analytics",
    "settings.store": "Edit store details and publish the store",
    "audit.view": "View the audit log",
    "settings.billing": "Manage the subscription and invoices",
    "settings.payments": "Manage payment gateway credentials",
    "staff.manage": "Invite staff and manage roles",
    "store.delete": "Delete the store",
}

# Decided with the product owner: these stay with Owners and can't be put in a custom role.
OWNER_ONLY = frozenset({"settings.billing", "settings.payments", "staff.manage", "store.delete"})

OWNER, MANAGER, STAFF = "owner", "manager", "staff"
SYSTEM_ROLES: dict[str, frozenset[str]] = {
    OWNER: frozenset(PERMISSIONS),
    # PRD §3: catalog, inventory, orders (refunds included, confirmed), customers, coupons, shipping, reports.
    MANAGER: frozenset(
        {
            "catalog.view",
            "catalog.edit",
            "inventory.view",
            "inventory.adjust",
            "orders.view",
            "orders.manage",
            "orders.refund",
            "customers.view",
            "customers.edit",
            "discounts.view",
            "discounts.edit",
            "shipping.manage",
            "reports.view",
        }
    ),
    # PRD §3: process orders, update shipments, adjust stock. Customer details only inside orders (confirmed).
    STAFF: frozenset({"catalog.view", "inventory.view", "inventory.adjust", "orders.view", "orders.manage"}),
}


def read_write(view: str, edit: str) -> dict[str, tuple[str, ...]]:
    """required_permissions for a resource: `view` to read it, `edit` to change it."""
    return {"GET": (view,), "POST": (edit,), "PUT": (edit,), "PATCH": (edit,), "DELETE": (edit,)}


def codes_for(required: Any, method: str) -> tuple[str, ...] | None:
    """`required_permissions` is a tuple (every method) or a dict by HTTP method.
    HEAD and OPTIONS follow GET; a method the dict doesn't list gets None (refused)."""
    if not isinstance(required, dict):
        return required
    return required.get("GET" if method in ("HEAD", "OPTIONS") else method)


class HasPermission(BasePermission):
    """FR-RBAC-05. On the merchant surface (TenantMiddleware sets request.membership) a view
    must declare `required_permissions`; a view or method that has none is refused (fail closed)."""

    message = "You don't have permission to do this."

    def has_permission(self, request: Request, view: Any) -> bool:
        membership = getattr(request, "membership", None)
        if membership is None:  # auth, storefront and platform surfaces
            return True
        required = codes_for(getattr(view, "required_permissions", None), request.method or "")
        return required is not None and set(required) <= membership.permissions
