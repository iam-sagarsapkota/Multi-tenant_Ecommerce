from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from core.money import MoneyField, MoneySerializer

from ..models import Interval, Subscription, SubscriptionInvoice, SubscriptionPlan


@extend_schema_field(MoneySerializer)
class Money(MoneyField):
    pass


class PlanSerializer(serializers.ModelSerializer[SubscriptionPlan]):
    price_monthly = Money()
    price_yearly = Money()

    class Meta:
        model = SubscriptionPlan
        fields = ("code", "name", "price_monthly", "price_yearly", "limits")


class UsageSerializer(serializers.Serializer[None]):
    resource = serializers.CharField()
    current = serializers.IntegerField()
    limit = serializers.IntegerField(allow_null=True)


class SubscriptionSerializer(serializers.ModelSerializer[Subscription]):
    plan = PlanSerializer()
    scheduled_plan = PlanSerializer(allow_null=True)
    usage = UsageSerializer(many=True, source="usage_rows")

    class Meta:
        model = Subscription
        fields = (
            "status",
            "plan",
            "interval",
            "period_start",
            "period_end",
            "trial_ends_at",
            "scheduled_plan",
            "scheduled_interval",
            "cancel_at_period_end",
            "usage",
        )


class ChangePlanSerializer(serializers.Serializer[None]):
    plan_code = serializers.CharField()
    interval = serializers.ChoiceField(choices=Interval.choices)


class InvoiceSerializer(serializers.ModelSerializer[SubscriptionInvoice]):
    plan = serializers.CharField(source="plan.name")
    amount = Money()
    vat = Money()
    total = Money()

    class Meta:
        model = SubscriptionInvoice
        fields = (
            "id",
            "number",
            "kind",
            "plan",
            "interval",
            "period_start",
            "period_end",
            "amount",
            "vat",
            "total",
            "status",
            "due_at",
            "paid_at",
            "created_at",
        )
