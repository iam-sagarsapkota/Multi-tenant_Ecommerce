from django.core.cache import cache

HOST_CACHE_SECONDS = 300  # PRD §4.1: tenant lookup cached 5 min


def _key(host: str) -> str:
    return f"tenancy:host:{host}"


def tenant_id_for_host(host: str) -> str | None:
    """Map a Host header (subdomain or verified custom domain) to a tenant id."""
    from apps.tenants.models import TenantDomain

    host = host.split(":")[0].lower().rstrip(".")
    cached = cache.get(_key(host))
    if cached is None:
        domain = TenantDomain.objects.filter(domain=host, verified_at__isnull=False).first()
        cached = str(domain.tenant_id) if domain else ""
        cache.set(_key(host), cached, HOST_CACHE_SECONDS)
    return cached or None


def forget_host(host: str) -> None:
    cache.delete(_key(host.lower()))
