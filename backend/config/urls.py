from django.contrib import admin
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from apps.tenants.api import urls as tenant_urls
from core.api import health

urlpatterns = [
    path("health/live", health.live),
    path("health/ready", health.ready),
    path("api/v1/auth/", include("apps.accounts.api.urls")),
    path("api/v1/auth/", include(tenant_urls.auth_urlpatterns)),
    path("api/v1/merchant/", include(tenant_urls.merchant_urlpatterns)),
    path("api/v1/merchant/billing/", include("apps.billing.api.urls")),
    path("api/v1/merchant/", include("apps.catalog.api.urls")),
    path("api/v1/store/", include(tenant_urls.store_urlpatterns)),
    path("api/v1/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="schema")),
    path("django-admin/", admin.site.urls),
]

# Dev only (no-op unless DEBUG): Gunicorn doesn't serve /static/ like runserver does.
urlpatterns += staticfiles_urlpatterns()
