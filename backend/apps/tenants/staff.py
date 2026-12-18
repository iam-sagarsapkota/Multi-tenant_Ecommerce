"""Staff, roles and invitations (FR-RBAC-02 to 04). Runs inside the store's tenant context,
except the invitation-link functions, which find the store from the signed token."""

from datetime import datetime, timedelta
from uuid import UUID

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User, normalize_email
from apps.accounts.tasks import send_email
from apps.billing.limits import check_limit
from core.api.exceptions import ApiError
from core.audit import services as audit
from core.permissions import OWNER, OWNER_ONLY, PERMISSIONS, STAFF
from core.tenancy.context import tenant_context

from .models import Role, Tenant, TenantMembership

INVITE_TTL = timedelta(hours=72)
INVITE_SALT = "tenants.invite"
Status = TenantMembership.Status


def system_role(key: str) -> Role:
    return Role.objects.get(tenant=None, key=key)


def roles_for(tenant: Tenant) -> QuerySet[Role]:
    return Role.objects.filter(Q(tenant=None) | Q(tenant=tenant)).order_by(
        F("tenant_id").asc(nulls_first=True), "created_at"
    )


def members(tenant: Tenant) -> QuerySet[TenantMembership]:
    return (
        TenantMembership.objects.filter(tenant=tenant)
        .exclude(status=Status.REMOVED)
        .select_related("user", "role")
        .order_by("created_at")
    )


def count_staff_seats(tenant: Tenant) -> int:
    """Plan `staff` usage (confirmed rule): active non-owners plus unexpired invitations; owners are free."""
    return (
        TenantMembership.objects.filter(tenant=tenant)
        .exclude(role__key=OWNER)
        .filter(
            Q(status=Status.ACTIVE) | Q(status=Status.INVITED, invited_at__gt=timezone.now() - INVITE_TTL)
        )
        .count()
    )


# --- custom roles (FR-RBAC-03) -------------------------------------------------------------


def _clean_codes(codes: list[str]) -> list[str]:
    unknown = sorted(set(codes) - PERMISSIONS.keys())
    if unknown:
        raise ValidationError({"permissions": [f"Unknown permission: {', '.join(unknown)}."]})
    reserved = sorted(set(codes) & OWNER_ONLY)
    if reserved:
        raise ValidationError({"permissions": [f"Only owners can have: {', '.join(reserved)}."]})
    return sorted(set(codes))


def _custom_role(tenant: Tenant, role_id: UUID | str) -> Role:
    role = Role.objects.filter(tenant=tenant, pk=role_id).first()
    if role is None:
        raise ApiError("not_found", "Role not found.", status_code=status.HTTP_404_NOT_FOUND)
    return role


def create_role(*, tenant: Tenant, actor: User, name: str, permissions: list[str]) -> Role:
    check_limit(tenant=tenant, resource="custom_roles")
    codes = _clean_codes(permissions)
    if roles_for(tenant).filter(name__iexact=name).exists():
        raise ValidationError({"name": ["A role with this name already exists."]})
    role = Role.objects.create(tenant=tenant, name=name, permissions=codes)
    audit.record(
        action="role.created", actor=actor, target=role, changes={"name": name, "permissions": codes}
    )
    return role


def update_role(
    *, tenant: Tenant, actor: User, role_id: UUID | str, name: str, permissions: list[str]
) -> Role:
    check_limit(tenant=tenant, resource="custom_roles")
    role = _custom_role(tenant, role_id)
    codes = _clean_codes(permissions)
    if roles_for(tenant).filter(name__iexact=name).exclude(pk=role.pk).exists():
        raise ValidationError({"name": ["A role with this name already exists."]})
    changes = {"name": [role.name, name], "permissions": [role.permissions, codes]}
    role.name, role.permissions = name, codes
    role.save(update_fields=["name", "permissions", "updated_at"])
    audit.record(action="role.updated", actor=actor, target=role, changes=changes)
    return role


def delete_role(*, tenant: Tenant, actor: User, role_id: UUID | str) -> None:
    role = _custom_role(tenant, role_id)
    if members(tenant).filter(role=role).exists():
        raise ApiError(
            "role_in_use", "Move its members to another role first.", status_code=status.HTTP_409_CONFLICT
        )
    # Only removed members are left on it; keep their rows (history) on a system role.
    TenantMembership.objects.filter(role=role).update(role=system_role(STAFF))
    audit.record(action="role.deleted", actor=actor, target=role, changes={"name": role.name})
    role.delete()


# --- invitations (FR-RBAC-04) --------------------------------------------------------------


def _assignable_role(tenant: Tenant, role_id: UUID | str) -> Role:
    role = roles_for(tenant).filter(pk=role_id).first()
    if role is None:
        raise ValidationError({"role_id": ["Unknown role."]})
    return role


def _invite_token(m: TenantMembership, invited_at: datetime) -> str:
    # Bound to invited_at, so re-sending an invitation makes the older link useless.
    data = {"t": str(m.tenant_id), "m": str(m.pk), "at": invited_at.isoformat()}
    return signing.dumps(data, salt=INVITE_SALT)


def invite(*, tenant: Tenant, actor: User, email: str, role_id: UUID | str) -> TenantMembership:
    email = normalize_email(email)
    role = _assignable_role(tenant, role_id)
    user = User.objects.filter(email=email).first()
    match = Q(invite_email=email) | Q(user=user) if user else Q(invite_email=email)
    with transaction.atomic():
        existing = TenantMembership.objects.select_for_update().filter(match).first()
        if existing and existing.status == Status.ACTIVE:
            raise ApiError(
                "already_member", "This person is already a member.", status_code=status.HTTP_409_CONFLICT
            )
        if role.key != OWNER:
            # A re-sent, still valid invitation already holds its seat.
            holds_seat = (
                existing is not None
                and existing.status == Status.INVITED
                and existing.role.key != OWNER
                and existing.invited_at > timezone.now() - INVITE_TTL
            )
            check_limit(tenant=tenant, resource="staff", adding=0 if holds_seat else 1)
        m = existing or TenantMembership(tenant=tenant)
        m.user, m.role, m.status, m.invite_email = user, role, Status.INVITED, email
        m.invited_at = invited_at = timezone.now()
        m.invited_by = actor
        m.save()
        audit.record(
            action="member.invited", actor=actor, target=m, changes={"email": email, "role": role.name}
        )
    link = f"{settings.MERCHANT_APP_URL}/invite?token={_invite_token(m, invited_at)}"
    body = (
        f"{actor.full_name or actor.email} invited you to join {tenant.name} as {role.name}.\n\n"
        f"Accept: {link}\n\nThis link expires in 72 hours."
    )
    transaction.on_commit(
        lambda: send_email.delay(to=email, subject=f"You're invited to {tenant.name}", body=body)
    )
    return m


def _invitation(token: str) -> tuple[Tenant, TenantMembership]:
    """Use inside the returned tenant's context."""
    invalid = ApiError("invite_invalid", "This invitation link is invalid or has expired.")
    try:
        data = signing.loads(token, salt=INVITE_SALT, max_age=INVITE_TTL)
    except signing.BadSignature as exc:  # includes SignatureExpired
        raise invalid from exc
    tenant = Tenant.objects.filter(pk=data["t"]).first()
    if tenant is None:
        raise invalid
    with tenant_context(tenant):
        m = (
            TenantMembership.objects.select_related("role")
            .filter(pk=data["m"], status=Status.INVITED)
            .first()
        )
    if m is None or m.invited_at is None or m.invited_at.isoformat() != data["at"]:
        raise invalid
    return tenant, m


def invitation_preview(*, token: str) -> dict[str, object]:
    tenant, m = _invitation(token)
    return {
        "store_name": tenant.name,
        "role": m.role.name,
        "email": m.invite_email,
        "has_account": User.objects.filter(email=m.invite_email).exists(),
    }


def accept_invitation(
    *, token: str, user: User | None, full_name: str = "", password: str = ""
) -> tuple[User, bool, Tenant]:
    """Existing account: the caller must be logged in as the invited email.
    No account yet: creates one from full_name + password; the email counts as verified,
    because the link proved the person reads that inbox. Returns (user, created, tenant)."""
    tenant, m = _invitation(token)
    existing = User.objects.filter(email=m.invite_email).first()
    created = False
    if existing is not None:
        if user is None or user.pk != existing.pk:
            raise ApiError(
                "login_required",
                f"Log in as {m.invite_email} to accept this invitation.",
                status_code=status.HTTP_401_UNAUTHORIZED,
            )
    else:
        if not full_name.strip():
            raise ValidationError({"full_name": ["This field is required."]})
        try:
            validate_password(password, user=User(email=m.invite_email, full_name=full_name))
        except DjangoValidationError as exc:
            raise ValidationError({"password": exc.messages}) from exc
    with transaction.atomic(), tenant_context(tenant):
        m = TenantMembership.objects.select_for_update().get(pk=m.pk, status=Status.INVITED)
        if existing is None:
            existing = User.objects.create_user(
                email=m.invite_email, password=password, full_name=full_name.strip()
            )
            existing.email_verified_at = timezone.now()
            existing.save(update_fields=["email_verified_at"])
            created = True
        m.user, m.status, m.invite_email, m.invited_at = existing, Status.ACTIVE, "", None
        m.save()
        audit.record(action="member.joined", actor=existing, target=m, changes={"role": m.role.name})
    return existing, created, tenant


# --- members (FR-RBAC-02) ------------------------------------------------------------------


def _member(tenant: Tenant, member_id: UUID | str) -> TenantMembership:
    m = members(tenant).select_for_update(of=("self",)).filter(pk=member_id).first()
    if m is None:
        raise ApiError("not_found", "Member not found.", status_code=status.HTTP_404_NOT_FOUND)
    return m


def _leaving_ownership(tenant: Tenant, m: TenantMembership) -> None:
    """Called when an active owner stops being one: refuse if they're the last, and move the
    store's account owner (billing emails, onboarding) to another owner if it was them."""
    if m.status != Status.ACTIVE or m.role.key != OWNER:
        return
    others = (
        TenantMembership.objects.select_for_update()  # two owners demoting each other can't both win
        .filter(tenant=tenant, status=Status.ACTIVE, role__key=OWNER)
        .exclude(pk=m.pk)
        .order_by("created_at")
    )
    successor = next(iter(others), None)
    if successor is None:
        raise ApiError(
            "last_owner", "A store needs at least one owner.", status_code=status.HTTP_409_CONFLICT
        )
    if tenant.owner_id == m.user_id:
        Tenant.objects.filter(pk=tenant.pk).update(owner_id=successor.user_id)


def change_role(
    *, tenant: Tenant, actor: User, member_id: UUID | str, role_id: UUID | str
) -> TenantMembership:
    with transaction.atomic():
        m = _member(tenant, member_id)
        role = _assignable_role(tenant, role_id)
        if role.pk == m.role_id:
            return m
        if role.key != OWNER:
            _leaving_ownership(tenant, m)
            if m.role.key == OWNER:  # was a free owner seat, now a staff seat
                check_limit(tenant=tenant, resource="staff")
        changes = {"role": [m.role.name, role.name]}
        m.role = role
        m.save(update_fields=["role", "updated_at"])
        audit.record(action="member.role_changed", actor=actor, target=m, changes=changes)
    return m


def remove_member(*, tenant: Tenant, actor: User, member_id: UUID | str) -> None:
    """Removes a member or revokes an invitation. Access ends on their next request,
    because TenantMiddleware checks the membership every time."""
    with transaction.atomic():
        m = _member(tenant, member_id)
        _leaving_ownership(tenant, m)
        action = "member.removed" if m.status == Status.ACTIVE else "member.invite_revoked"
        audit.record(
            action=action,
            actor=actor,
            target=m,
            changes={"email": m.invite_email or (m.user.email if m.user else "")},
        )
        if m.user is None:  # invitation to someone without an account: nothing worth keeping
            m.delete()
            return
        m.status, m.invite_email, m.invited_at = Status.REMOVED, "", None
        m.save()
