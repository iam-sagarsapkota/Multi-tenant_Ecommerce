import uuid
from typing import Any

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q

from core.permissions import SYSTEM_ROLES
from core.tenancy.models import TenantOwnedModel
from core.tenancy.resolver import forget_host


class Tenant(models.Model):
    """One store. Global table: it defines tenancy rather than belonging to a tenant."""

    class Status(models.TextChoices):
        ONBOARDING = "onboarding"
        ACTIVE = "active"
        SUSPENDED = "suspended"
        CLOSED = "closed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=30, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ONBOARDING)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    pan_vat_no = models.CharField(max_length=20, blank=True)
    logo_key = models.CharField(max_length=255, blank=True)
    settings = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "tenants"

    def __str__(self) -> str:
        return self.slug


class TenantDomain(models.Model):
    """Hostnames that serve a tenant's storefront: its subdomain and any custom domains."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="domains")
    domain = models.CharField(max_length=253, unique=True)
    is_primary = models.BooleanField(default=False)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "tenant_domains"

    def __str__(self) -> str:
        return self.domain

    # The host->tenant lookup is cached; any change must drop the cached entry.
    def save(self, *args: Any, **kwargs: Any) -> None:
        self.domain = self.domain.lower()
        super().save(*args, **kwargs)
        forget_host(self.domain)

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        forget_host(self.domain)
        return super().delete(*args, **kwargs)


class Role(models.Model):
    """System roles (tenant NULL, `key` set, codes in core.permissions.SYSTEM_ROLES) are seeded by
    migration; custom roles (FR-RBAC-03) belong to one tenant and store their own codes.
    RLS: a store sees system roles and its own; it writes only its own."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, null=True, blank=True, related_name="+")
    key = models.CharField(max_length=16, blank=True)
    name = models.CharField(max_length=60)
    permissions = ArrayField(models.CharField(max_length=40), default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "roles"
        constraints = [
            models.UniqueConstraint(fields=["key"], condition=~Q(key=""), name="uniq_system_role"),
            models.UniqueConstraint(fields=["tenant", "name"], name="uniq_role_name"),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def permission_set(self) -> frozenset[str]:
        return SYSTEM_ROLES[self.key] if self.key else frozenset(self.permissions)


class TenantMembership(TenantOwnedModel):
    """A platform user's seat in one store, with one role.

    An invitation is a row with status=invited: `invite_email` is where the link went and `user`
    is set only if that email already had an account. The link is valid for 72 h (FR-RBAC-04).
    """

    class Status(models.TextChoices):
        INVITED = "invited"
        ACTIVE = "active"
        REMOVED = "removed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name="memberships"
    )
    role = models.ForeignKey(Role, on_delete=models.PROTECT, related_name="+")
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.INVITED)
    invite_email = models.EmailField(blank=True)
    invited_at = models.DateTimeField(null=True, blank=True)
    invited_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )

    class Meta:
        db_table = "tenant_memberships"
        constraints = [
            models.UniqueConstraint(fields=["tenant", "user"], name="uniq_membership"),
            models.UniqueConstraint(
                fields=["tenant", "invite_email"], condition=~Q(invite_email=""), name="uniq_invite_email"
            ),
            models.CheckConstraint(
                condition=~Q(status="invited") | Q(invited_at__isnull=False), name="invite_has_time"
            ),
            models.CheckConstraint(
                condition=Q(status="invited") | Q(user__isnull=False), name="member_has_user"
            ),
        ]

    @property
    def permissions(self) -> frozenset[str]:
        return self.role.permission_set

    def __str__(self) -> str:
        return f"{self.user_id}@{self.tenant_id}"
