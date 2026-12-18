"""Merchant sign-up (FR-TEN-01/02) and the onboarding wizard (FR-TEN-03)."""

import re
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import ValidationError

from apps.accounts.models import User
from apps.accounts.services import Session, issue_session, register_user
from apps.billing.services import start_trial
from core.api.exceptions import ApiError
from core.audit import services as audit
from core.nepal.phone import normalize_phone
from core.permissions import OWNER
from core.tenancy.context import tenant_context

from .models import Tenant, TenantDomain, TenantMembership
from .staff import system_role

# Subdomains the platform uses or may need, plus generic names that invite phishing.
RESERVED_SLUGS = frozenset(
    [
        "www",
        "api",
        "admin",
        "app",
        "apps",
        "merchant",
        "merchants",
        "store",
        "stores",
        "shop",
        "shops",
        "platform",
        "dashboard",
        "billing",
        "auth",
        "login",
        "logout",
        "signup",
        "register",
        "account",
        "accounts",
        "static",
        "media",
        "assets",
        "cdn",
        "img",
        "mail",
        "email",
        "smtp",
        "ftp",
        "ns",
        "ns1",
        "ns2",
        "help",
        "support",
        "status",
        "docs",
        "blog",
        "news",
        "about",
        "contact",
        "legal",
        "terms",
        "privacy",
        "security",
        "root",
        "system",
        "test",
        "dev",
        "staging",
        "demo-admin",
        "webhooks",
        "checkout",
        "pay",
        "payments",
        "esewa",
        "khalti",
        "fonepay",
        "connectips",
    ]
)
_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,28}[a-z0-9]$")
_PAN = re.compile(r"^\d{9}$")

ONBOARDING_STEPS = ("store_details", "first_product", "shipping", "payment")


def slug_problem(slug: str) -> str | None:
    """Why `slug` cannot be used, or None if it is free (FR-TEN-02)."""
    if not _SLUG.match(slug) or "--" in slug:
        return "Use 3-30 lowercase letters, digits or single hyphens, not at the start or end."
    if slug in RESERVED_SLUGS:
        return "This name is reserved."
    if Tenant.objects.filter(slug=slug).exists():
        return "This name is already taken."
    return None


def signup_merchant(
    *, email: str, password: str, full_name: str, store_name: str, slug: str
) -> tuple[Session, Tenant]:
    """FR-TEN-01: user, store (status onboarding), its subdomain, the owner membership and
    the 14-day trial subscription (FR-BIL-02), all in one transaction."""
    slug = slug.strip().lower()
    if problem := slug_problem(slug):
        raise ValidationError({"slug": [problem]})
    with transaction.atomic():
        user = register_user(email=email, password=password, full_name=full_name)
        try:
            with transaction.atomic():
                tenant = Tenant.objects.create(name=store_name.strip(), slug=slug, owner=user)
                TenantDomain.objects.create(
                    tenant=tenant,
                    domain=f"{slug}.{settings.PLATFORM_ROOT_DOMAIN}",
                    is_primary=True,
                    verified_at=timezone.now(),  # platform subdomains need no DNS proof
                )
        except IntegrityError as exc:  # lost a race for the same slug
            raise ValidationError({"slug": ["This name is already taken."]}) from exc
        with tenant_context(tenant):
            TenantMembership(user=user, role=system_role(OWNER), status=TenantMembership.Status.ACTIVE).save()
            start_trial(tenant=tenant)
            audit.record(action="tenant.created", actor=user, target=tenant)
    return issue_session(user=user), tenant


# --- onboarding --------------------------------------------------------------------------


def onboarding_state(*, tenant: Tenant) -> dict[str, Any]:
    """Checklist for the dashboard. A store can go live once every step is done and the
    owner's email is verified (FR-AUTH-02)."""
    done: dict[str, str] = tenant.settings.get("onboarding", {})
    steps = [{"key": key, "done": key in done, "done_at": done.get(key)} for key in ONBOARDING_STEPS]
    email_verified = tenant.owner.email_verified_at is not None
    blockers = [s["key"] for s in steps if not s["done"]]
    if not email_verified:
        blockers.append("email_verification")
    return {
        "status": tenant.status,
        "steps": steps,
        "email_verified": email_verified,
        "blockers": blockers,
        "can_publish": tenant.status == Tenant.Status.ONBOARDING and not blockers,
    }


def _locked(tenant: Tenant) -> Tenant:
    # settings is one JSON document: lock the row so concurrent step updates don't overwrite each other.
    return Tenant.objects.select_for_update().select_related("owner").get(pk=tenant.pk)


def mark_step_done(*, tenant: Tenant, step: str) -> None:
    """Called by the module that completes a step (catalog, shipping, payments). Idempotent."""
    if step not in ONBOARDING_STEPS:
        raise ValueError(f"unknown onboarding step {step!r}")
    with transaction.atomic():
        locked = _locked(tenant)
        progress = locked.settings.setdefault("onboarding", {})
        if step not in progress:
            progress[step] = timezone.now().isoformat()
            locked.save(update_fields=["settings", "updated_at"])
    tenant.refresh_from_db(fields=["settings"])


def store_details(*, tenant: Tenant) -> dict[str, Any]:
    contact = tenant.settings.get("contact", {})
    return {
        "name": tenant.name,
        "pan_vat_no": tenant.pan_vat_no,
        "contact_email": contact.get("email", ""),
        "contact_phone": contact.get("phone", ""),
        "address": contact.get("address", ""),
    }


def update_store_details(
    *,
    tenant: Tenant,
    actor: User,
    name: str,
    contact_email: str,
    contact_phone: str,
    pan_vat_no: str = "",
    address: str = "",
) -> dict[str, Any]:
    """Wizard step 1. Phone is stored in E.164; PAN/VAT, if given, is 9 digits."""
    errors: dict[str, list[str]] = {}
    try:
        phone = normalize_phone(contact_phone)
    except ValueError as exc:
        errors["contact_phone"] = [str(exc)]
    if pan_vat_no and not _PAN.match(pan_vat_no):
        errors["pan_vat_no"] = ["PAN/VAT number is 9 digits."]
    if errors:
        raise ValidationError(errors)

    with transaction.atomic():
        locked = _locked(tenant)
        before = store_details(tenant=locked)
        locked.name = name.strip()
        locked.pan_vat_no = pan_vat_no
        locked.settings["contact"] = {
            "email": contact_email.lower(),
            "phone": phone,
            "address": address.strip(),
        }
        locked.settings.setdefault("onboarding", {}).setdefault("store_details", timezone.now().isoformat())
        locked.save(update_fields=["name", "pan_vat_no", "settings", "updated_at"])
        after = store_details(tenant=locked)
        changes = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
        if changes:
            audit.record(action="settings.store_details", actor=actor, target=locked, changes=changes)
    tenant.refresh_from_db()
    return after


def publish_store(*, tenant: Tenant, actor: User) -> Tenant:
    """Last wizard step: onboarding -> active, which opens the storefront for orders."""
    with transaction.atomic():
        locked = _locked(tenant)
        if locked.status != Tenant.Status.ONBOARDING:
            raise ApiError(
                "already_published", "This store is already live.", status_code=status.HTTP_409_CONFLICT
            )
        state = onboarding_state(tenant=locked)
        if state["blockers"]:
            raise ApiError(
                "onboarding_incomplete",
                "Finish the onboarding checklist before publishing.",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                details={"blockers": state["blockers"]},
            )
        locked.status = Tenant.Status.ACTIVE
        locked.save(update_fields=["status", "updated_at"])
        audit.record(
            action="tenant.published",
            actor=actor,
            target=locked,
            changes={"status": [Tenant.Status.ONBOARDING, Tenant.Status.ACTIVE]},
        )
    tenant.refresh_from_db()
    return tenant
