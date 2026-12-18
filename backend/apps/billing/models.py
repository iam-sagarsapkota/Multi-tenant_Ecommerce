import uuid
from typing import Any

from django.core.exceptions import ValidationError
from django.db import models

from core.money import vat_on
from core.tenancy.models import TenantOwnedModel

# FR-BIL-01. Counted limits are integers, or null for "no limit"; feature flags are booleans.
COUNT_LIMITS = ("products", "staff", "orders_per_month", "storage_mb")
FEATURE_LIMITS = ("custom_domain", "custom_roles")


class Interval(models.TextChoices):
    MONTHLY = "monthly"
    YEARLY = "yearly"


class SubscriptionPlan(models.Model):
    """Created and edited by the super admin; no plans are seeded (PRD open question Q1).

    Prices are integer paisa, VAT-exclusive: invoices add 13% VAT on top.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    code = models.SlugField(max_length=40, unique=True)
    name = models.CharField(max_length=80)
    price_monthly = models.BigIntegerField(help_text="Paisa, excluding VAT.")
    price_yearly = models.BigIntegerField(help_text="Paisa, excluding VAT.")
    limits = models.JSONField(
        default=dict,
        help_text="products, staff, orders_per_month, storage_mb: integer or null (no limit); "
        "custom_domain, custom_roles: true/false.",
    )
    is_public = models.BooleanField(default=True, help_text="Hidden plans can't be chosen by merchants.")
    is_trial = models.BooleanField(
        default=False, help_text="New stores start their 14-day trial on this plan."
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "subscription_plans"
        constraints = [
            models.UniqueConstraint(
                fields=["is_trial"], condition=models.Q(is_trial=True), name="one_trial_plan"
            ),
            models.CheckConstraint(
                condition=models.Q(price_monthly__gte=0, price_yearly__gte=0), name="plan_prices_not_negative"
            ),
        ]

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        errors = []
        for key in COUNT_LIMITS:
            value = self.limits.get(key, "missing")
            if not (value is None or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)):
                errors.append(f"{key} must be a non-negative integer or null")
        for key in FEATURE_LIMITS:
            if not isinstance(self.limits.get(key), bool):
                errors.append(f"{key} must be true or false")
        unknown = set(self.limits) - {*COUNT_LIMITS, *FEATURE_LIMITS}
        if unknown:
            errors.append(f"unknown limits: {', '.join(sorted(unknown))}")
        if errors:
            raise ValidationError({"limits": errors})

    def price(self, interval: str) -> int:
        return self.price_yearly if interval == Interval.YEARLY else self.price_monthly


class Subscription(TenantOwnedModel):
    """The store's single current subscription (one row per tenant, updated in place)."""

    class Status(models.TextChoices):
        TRIALING = "trialing"
        ACTIVE = "active"
        PAST_DUE = "past_due"
        CANCELLED = "cancelled"
        EXPIRED = "expired"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="+")
    interval = models.CharField(max_length=8, choices=Interval.choices, default=Interval.MONTHLY)
    status = models.CharField(max_length=16, choices=Status.choices)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    trial_ends_at = models.DateTimeField(null=True, blank=True)
    cancel_at_period_end = models.BooleanField(default=False)
    # Downgrades and plan choices made during the trial take effect at period end (FR-BIL-05).
    scheduled_plan = models.ForeignKey(
        SubscriptionPlan, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    scheduled_interval = models.CharField(max_length=8, choices=Interval.choices, blank=True)
    grace_reminders_sent = models.JSONField(default=list, blank=True)  # grace days already reminded

    class Meta:
        db_table = "subscriptions"
        constraints = [models.UniqueConstraint(fields=["tenant"], name="one_subscription_per_tenant")]

    def __str__(self) -> str:
        return f"{self.tenant_id}: {self.plan_id} ({self.status})"


class SubscriptionInvoice(TenantOwnedModel):
    """What the platform bills a merchant. amount excludes VAT; total = amount + vat (FR-BIL-07)."""

    class Status(models.TextChoices):
        OPEN = "open"
        PAID = "paid"
        VOID = "void"

    class Kind(models.TextChoices):
        RENEWAL = "renewal"
        UPGRADE = "upgrade"

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    subscription = models.ForeignKey(Subscription, on_delete=models.PROTECT, related_name="invoices")
    number = models.CharField(max_length=32, unique=True)
    kind = models.CharField(max_length=16, choices=Kind.choices)
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="+")
    previous_plan = models.ForeignKey(
        SubscriptionPlan,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="+",
        help_text="Upgrades only: the plan the store returns to if this invoice goes unpaid.",
    )
    interval = models.CharField(max_length=8, choices=Interval.choices)
    period_start = models.DateTimeField()
    period_end = models.DateTimeField()
    amount = models.BigIntegerField()
    vat = models.BigIntegerField()
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.OPEN)
    due_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    payment_id = models.UUIDField(null=True, blank=True, help_text="Gateway payment (step 12).")
    payment_reference = models.CharField(max_length=120, blank=True, help_text="Manual payment reference.")

    class Meta:
        db_table = "subscription_invoices"
        indexes = [models.Index(fields=["tenant", "status", "-created_at"], name="sub_invoice_tenant_status")]

    def __str__(self) -> str:
        return self.number

    @property
    def total(self) -> int:
        return self.amount + self.vat

    def save(self, *args: Any, **kwargs: Any) -> None:
        if self._state.adding and self.vat is None:
            self.vat = vat_on(self.amount)
        super().save(*args, **kwargs)


class InvoiceSequence(models.Model):
    """Platform-wide invoice counter per calendar year: SUB-2026-000123 (confirmed with the user)."""

    year = models.PositiveSmallIntegerField(primary_key=True)
    last = models.PositiveIntegerField(default=0)

    class Meta:
        db_table = "subscription_invoice_sequences"

    def __str__(self) -> str:
        return f"{self.year}: {self.last}"
