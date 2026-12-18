from django.contrib import admin

from .models import User


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    list_display = ("email", "full_name", "is_platform_admin", "is_active", "email_verified_at", "created_at")
    search_fields = ("email", "full_name")
    list_filter = ("is_platform_admin", "is_active")
    exclude = ("password",)
    readonly_fields = ("last_login", "created_at", "updated_at")
