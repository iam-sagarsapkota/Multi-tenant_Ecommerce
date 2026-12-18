"""Settings shared by every environment. Values come from the environment (12-factor)."""

from datetime import timedelta
from pathlib import Path

import environ
from celery.schedules import crontab

BASE_DIR = Path(__file__).resolve().parent.parent.parent
env = environ.Env()
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("DJANGO_SECRET_KEY")
DEBUG = env.bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])
AUTH_USER_MODEL = "accounts.User"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "rest_framework",
    "drf_spectacular",
    "core.audit",
    "core.storage",
    "apps.accounts",
    "apps.tenants",
    "apps.billing",
    "apps.catalog",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "core.api.middleware.RequestIdMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.tenancy.middleware.TenantMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {"default": env.db("DATABASE_URL")}
DATABASES["default"]["ATOMIC_REQUESTS"] = False
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Redis: DB 0 = cache, DB 1 = Celery broker (PRD §13).
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": env("REDIS_CACHE_URL"),
    }
}
CELERY_BROKER_URL = env("CELERY_BROKER_URL")
CELERY_TASK_DEFAULT_QUEUE = "default"
# FR-NOT-05 queues. Unlisted tasks go to "default".
CELERY_TASK_ROUTES = {
    "apps.catalog.tasks.process_product_image": {"queue": "media"},
    "apps.catalog.tasks.run_catalog_job": {"queue": "reports"},
}
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TIMEZONE = "UTC"
CELERY_BEAT_SCHEDULE = {
    "billing-hourly": {"task": "apps.billing.tasks.run_billing", "schedule": crontab(minute=5)},
    "purge-refresh-tokens-daily": {
        "task": "apps.accounts.tasks.purge_expired_refresh_tokens",
        "schedule": crontab(hour=21, minute=15),  # 03:00 Nepal time
    },
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework_simplejwt.authentication.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
        "core.permissions.HasPermission",
    ],
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.ScopedRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"auth": "10/min", "slug_check": "60/min", "invite": "20/min"},
    "EXCEPTION_HANDLER": "core.api.exceptions.exception_handler",
    # Requests arrive through exactly one proxy (nginx); trust only its X-Forwarded-For entry.
    "NUM_PROXIES": env.int("NUM_PROXIES", default=1),
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=15),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "SIGNING_KEY": env("JWT_SIGNING_KEY", default=SECRET_KEY),
    "USER_ID_FIELD": "id",
    "UPDATE_LAST_LOGIN": False,
    # Access tokens embed a hash of the password hash, so a password change kills them.
    "CHECK_REVOKE_TOKEN": True,
}
AUTH_COOKIE_SECURE = env.bool("AUTH_COOKIE_SECURE", default=True)
PASSWORD_RESET_TIMEOUT = 3600  # FR-AUTH-05: 1 h

MAILERS = {
    "default": {
        "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
        "OPTIONS": {
            "host": env("EMAIL_HOST", default="localhost"),
            "port": env.int("EMAIL_PORT", default=587),
            "username": env("EMAIL_HOST_USER", default=""),
            "password": env("EMAIL_HOST_PASSWORD", default=""),
            "use_tls": env.bool("EMAIL_USE_TLS", default=True),
        },
    }
}
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="no-reply@platform.com.np")
MERCHANT_APP_URL = env("MERCHANT_APP_URL", default="http://merchant.localhost")
# Storefronts live at {slug}.{PLATFORM_ROOT_DOMAIN} (open question Q2: final domain).
PLATFORM_ROOT_DOMAIN = env("PLATFORM_ROOT_DOMAIN", default="localhost")
SPECTACULAR_SETTINGS = {
    "TITLE": "SaaS E-commerce API",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "ENUM_NAME_OVERRIDES": {
        "TenantStatusEnum": "apps.tenants.models.Tenant.Status",
        "SubscriptionStatusEnum": "apps.billing.models.Subscription.Status",
        "InvoiceStatusEnum": "apps.billing.models.SubscriptionInvoice.Status",
        "IntervalEnum": "apps.billing.models.Interval",
        "ProductStatusEnum": "apps.catalog.models.Product.Status",
        "ImageStatusEnum": "apps.catalog.models.ProductImage.Status",
        "JobStatusEnum": "apps.catalog.models.CatalogJob.Status",
        "JobKindEnum": "apps.catalog.models.CatalogJob.Kind",
    },
}

# Seller details printed on subscription invoices (FR-BIL-07). No defaults: invoice PDFs
# return 503 platform_details_missing until these are configured.
PLATFORM_BILLING = {
    "legal_name": env("PLATFORM_LEGAL_NAME", default=""),
    "pan_vat_no": env("PLATFORM_PAN_VAT_NO", default=""),
    "address": env("PLATFORM_ADDRESS", default=""),
}

# Object storage (S3 API; MinIO in development). Uploads go straight from the browser to the
# bucket with presigned POSTs (FR-CAT-04); the public endpoint is what browsers can reach.
S3 = {
    "endpoint_url": env("S3_ENDPOINT_URL", default=None),
    "public_endpoint_url": env("S3_PUBLIC_ENDPOINT_URL", default=None),
    "region": env("S3_REGION", default="us-east-1"),
    "access_key": env("S3_ACCESS_KEY", default=""),
    "secret_key": env("S3_SECRET_KEY", default=""),
    "bucket": env("S3_BUCKET", default="saas-media"),
}
# Base URL for public media (CDN in production; PRD §10.2).
MEDIA_PUBLIC_URL = env("MEDIA_PUBLIC_URL", default="http://localhost:9000/saas-media")
