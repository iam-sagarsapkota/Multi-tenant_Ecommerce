import factory
from django.utils import timezone

from apps.accounts.tests.factories import UserFactory
from apps.tenants.models import Role, Tenant, TenantDomain, TenantMembership


class TenantFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Tenant

    name = factory.Sequence(lambda n: f"Store {n}")
    slug = factory.Sequence(lambda n: f"store-{n}")
    owner = factory.SubFactory(UserFactory)
    status = Tenant.Status.ACTIVE


class TenantDomainFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = TenantDomain

    tenant = factory.SubFactory(TenantFactory)
    domain = factory.LazyAttribute(lambda d: f"{d.tenant.slug}.localhost")
    is_primary = True
    verified_at = factory.LazyFunction(timezone.now)


class TenantOwnedFactory(factory.django.DjangoModelFactory):
    """Base for TenantOwnedModel factories: saves directly, because the default manager
    refuses to work without a tenant context (tests pass the tenant explicitly)."""

    class Meta:
        abstract = True

    tenant = factory.SubFactory(TenantFactory)

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        obj = model_class(*args, **kwargs)
        obj.save()
        return obj


class MembershipFactory(TenantOwnedFactory):
    class Meta:
        model = TenantMembership

    user = factory.SubFactory(UserFactory)
    role = factory.LazyFunction(lambda: Role.objects.get(key="owner"))
    status = TenantMembership.Status.ACTIVE
