"""Money is integer paisa (1 NPR = 100 paisa), never floats (PRD §6)."""

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

CURRENCY = "NPR"
DEFAULT_VAT_RATE = Decimal("0.13")  # PRD §7.2


def vat_on(amount: int, rate: Decimal = DEFAULT_VAT_RATE) -> int:
    """VAT for a VAT-exclusive amount, rounded half-up to the paisa."""
    return int((Decimal(amount) * rate).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def format_npr(paisa: int) -> str:
    """12345678 -> 'Rs. 123,456.78' (PRD §9 'formatted')."""
    sign = "-" if paisa < 0 else ""
    rupees, cents = divmod(abs(paisa), 100)
    return f"{sign}Rs. {rupees:,}.{cents:02d}"


def money(paisa: int) -> dict[str, Any]:
    return {"amount": paisa, "currency": CURRENCY, "formatted": format_npr(paisa)}


class MoneyField(serializers.Field):
    """Read-only API shape: {"amount": 125000, "currency": "NPR", "formatted": "Rs. 1,250.00"}."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs["read_only"] = True
        super().__init__(**kwargs)

    def to_representation(self, value: int) -> dict[str, Any]:
        return money(value)


class MoneySerializer(serializers.Serializer[None]):
    """Schema twin of MoneyField, for OpenAPI."""

    amount = serializers.IntegerField()
    currency = serializers.CharField()
    formatted = serializers.CharField()


@extend_schema_field(MoneySerializer)
class Money(MoneyField):
    """MoneyField documented in the OpenAPI schema as the Money object."""
