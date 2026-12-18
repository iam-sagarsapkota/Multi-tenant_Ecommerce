import pytest
from django.core.cache import cache
from rest_framework.test import APIClient


@pytest.fixture(autouse=True)
def _clear_cache():
    """Throttle counters and lockouts live in Redis; isolate every test."""
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api():
    return APIClient()


class StoreCtx:
    """One store with an active member and that member's API credentials."""

    def __init__(self) -> None:
        from apps.accounts.services import issue_session
        from apps.billing.tests.factories import SubscriptionFactory
        from apps.tenants.tests.factories import MembershipFactory

        self.membership = MembershipFactory()
        self.tenant = self.membership.tenant
        self.user = self.membership.user
        self.subscription = SubscriptionFactory(tenant=self.tenant)
        self.access = issue_session(user=self.user).access

    def headers(self, tenant=None) -> dict[str, str]:
        return {
            "HTTP_AUTHORIZATION": f"Bearer {self.access}",
            "HTTP_X_TENANT_ID": str((tenant or self.tenant).pk),
        }


@pytest.fixture
def store_a(db):
    return StoreCtx()


@pytest.fixture
def store_b(db):
    return StoreCtx()


@pytest.fixture
def trial_plan(db):
    from apps.billing.tests.factories import PlanFactory

    return PlanFactory(code="trial", name="Trial", is_trial=True)
