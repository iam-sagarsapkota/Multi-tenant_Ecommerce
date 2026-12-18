from django.apps import AppConfig


class TenantsConfig(AppConfig):
    name = "apps.tenants"
    label = "tenants"

    def ready(self) -> None:
        from apps.billing.limits import register_usage

        from .staff import count_staff_seats

        register_usage("staff", count_staff_seats)
