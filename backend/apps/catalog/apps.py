from django.apps import AppConfig


class CatalogConfig(AppConfig):
    name = "apps.catalog"
    label = "catalog"

    def ready(self) -> None:
        from apps.billing.limits import register_usage

        from .selectors import count_products, storage_mb

        register_usage("products", count_products)
        register_usage("storage_mb", storage_mb)
