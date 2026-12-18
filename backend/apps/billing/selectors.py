from django.db.models import QuerySet

from apps.tenants.models import Tenant

from .models import Subscription, SubscriptionInvoice, SubscriptionPlan


def public_plans() -> list[SubscriptionPlan]:
    return list(SubscriptionPlan.objects.filter(is_public=True).order_by("price_monthly"))


def current_subscription(*, tenant: Tenant) -> Subscription | None:
    return Subscription.objects.select_related("plan", "scheduled_plan").filter(tenant=tenant).first()


def invoices(*, tenant: Tenant) -> QuerySet[SubscriptionInvoice]:
    return SubscriptionInvoice.objects.filter(tenant=tenant).select_related("plan")


def read_only_reason(*, tenant: Tenant) -> str | None:
    """Why the dashboard is read-only: suspended store (FR-TEN-05), expired (FR-BIL-04) or cancelled."""
    if tenant.status == Tenant.Status.SUSPENDED:
        return "store_suspended"
    sub = Subscription.objects.filter(tenant=tenant).only("status").first()
    if sub is not None and sub.status == Subscription.Status.EXPIRED:
        return "subscription_expired"
    if sub is not None and sub.status == Subscription.Status.CANCELLED:
        return "subscription_cancelled"
    return None


def can_take_orders(*, tenant: Tenant) -> bool:
    """Storefront accepts orders: store published and subscription not expired.
    During the 7-day past_due grace period orders still flow (FR-BIL-04)."""
    if tenant.status != Tenant.Status.ACTIVE:
        return False
    sub = Subscription.objects.filter(tenant=tenant).only("status").first()
    return sub is not None and sub.status in (
        Subscription.Status.TRIALING,
        Subscription.Status.ACTIVE,
        Subscription.Status.PAST_DUE,
    )
