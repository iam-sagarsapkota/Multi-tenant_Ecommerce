from django.contrib import admin

from .models import Tenant, TenantDomain


class DomainInline(admin.TabularInline):
    model = TenantDomain
    extra = 0


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    list_display = ("slug", "name", "status", "owner", "created_at")
    search_fields = ("slug", "name")
    list_filter = ("status",)
    inlines = [DomainInline]
