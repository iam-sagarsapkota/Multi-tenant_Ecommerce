import uuid

from django.contrib.auth.models import AbstractBaseUser, BaseUserManager, PermissionsMixin
from django.db import models


def normalize_email(email: str) -> str:
    """Emails are case-insensitive identities: store and look them up lowercased."""
    return email.strip().lower()


class UserManager(BaseUserManager["User"]):
    def create_user(self, email: str, password: str | None = None, **extra: object) -> User:
        user = self.model(email=normalize_email(email), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user

    def create_superuser(self, email: str, password: str | None = None, **extra: object) -> User:
        extra.update(is_staff=True, is_superuser=True, is_platform_admin=True)
        return self.create_user(email, password, **extra)


class User(AbstractBaseUser, PermissionsMixin):
    """Platform user: super admins and merchant staff. Store customers live in `customers`."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid7, editable=False)
    email = models.EmailField(unique=True)
    full_name = models.CharField(max_length=150)
    phone_e164 = models.CharField(max_length=16, blank=True)
    is_platform_admin = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    is_staff = models.BooleanField(default=False, help_text="Can log into Django admin.")
    email_verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    EMAIL_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        db_table = "users"

    def __str__(self) -> str:
        return self.email


class IssuedRefreshToken(models.Model):
    """Allowlist of issued refresh tokens, grouped into rotation families.

    A token is valid only while its row exists, is unused and unrevoked. Presenting a
    used token means it was stolen or replayed, so the whole family is revoked (FR-AUTH-03).
    `subject_id` is not a FK so store customers (step 9) can share this table.
    """

    class UserType(models.TextChoices):
        USER = "user"
        CUSTOMER = "customer"

    jti = models.CharField(primary_key=True, max_length=64)
    family = models.UUIDField(db_index=True)
    user_type = models.CharField(max_length=16, choices=UserType.choices, default=UserType.USER)
    subject_id = models.UUIDField(db_index=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "refresh_tokens"

    def __str__(self) -> str:
        return self.jti
