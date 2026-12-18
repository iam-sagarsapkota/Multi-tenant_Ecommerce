from datetime import timedelta

import factory
from django.utils import timezone

from apps.billing.models import Interval, Subscription, SubscriptionPlan
from apps.tenants.tests.factories import TenantOwnedFactory

NO_LIMITS = {
    "products": None,
    "staff": None,
    "orders_per_month": None,
    "storage_mb": None,
    "custom_domain": True,
    "custom_roles": True,
}


class PlanFactory(factory.django.DjangoModelFactory):
    """Test-only plans; real plans are created by the super admin."""

    class Meta:
        model = SubscriptionPlan

    code = factory.Sequence(lambda n: f"plan-{n}")
    name = factory.Sequence(lambda n: f"Plan {n}")
    price_monthly = 100_000  # Rs. 1,000.00
    price_yearly = 1_000_000
    limits = factory.LazyFunction(lambda: dict(NO_LIMITS))


class SubscriptionFactory(TenantOwnedFactory):
    class Meta:
        model = Subscription

    plan = factory.SubFactory(PlanFactory)
    interval = Interval.MONTHLY
    status = Subscription.Status.ACTIVE
    period_start = factory.LazyFunction(timezone.now)
    period_end = factory.LazyAttribute(lambda s: s.period_start + timedelta(days=30))
