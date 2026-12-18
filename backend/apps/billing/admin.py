from django.contrib import admin

from .models import SubscriptionPlan


# Plans are global, so the app DB role can manage them. Subscriptions and invoices are
# tenant data behind RLS: their cross-tenant admin arrives with the platform console (step 16).
@admin.register(SubscriptionPlan)
class PlanAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "price_monthly", "price_yearly", "is_public", "is_trial")
    list_filter = ("is_public", "is_trial")
    search_fields = ("name", "code")
