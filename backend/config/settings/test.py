from .base import *  # noqa: F403
from .base import env

# Tests create/drop the test DB and switch roles in RLS tests, so they use the owner role.
DATABASES = {"default": env.db("MIGRATE_DATABASE_URL", default=env("DATABASE_URL"))}

PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]  # speed only
CELERY_TASK_ALWAYS_EAGER = True
ALLOWED_HOSTS = [".localhost"]

# Tests call cache.clear(): keep them off the dev stack's cache DB.
CACHES["default"]["LOCATION"] = env("REDIS_TEST_CACHE_URL", default=CACHES["default"]["LOCATION"])  # noqa: F405
