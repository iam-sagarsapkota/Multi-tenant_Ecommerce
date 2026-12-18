"""Platform-user authentication: registration, email verification, JWT sessions, password reset."""

import hashlib
import time
import uuid
from dataclasses import dataclass

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_decode, urlsafe_base64_encode
from rest_framework.exceptions import AuthenticationFailed, Throttled, ValidationError
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.utils import datetime_from_epoch

from core.api.exceptions import ApiError
from core.audit import services as audit

from .models import IssuedRefreshToken, User, normalize_email
from .tasks import send_email

VERIFY_SALT = "accounts.verify-email"
VERIFY_MAX_AGE = 24 * 3600
LOGIN_MAX_FAILURES = 5
LOGIN_LOCK_SECONDS = 15 * 60


@dataclass(frozen=True)
class Session:
    user: User
    refresh: str
    access: str


# --- registration and email verification -----------------------------------------------


def register_user(*, email: str, password: str, full_name: str) -> User:
    """Create a platform user (FR-AUTH-01) and email a verification link (FR-AUTH-02)."""
    email = normalize_email(email)
    try:
        validate_password(password, user=User(email=email, full_name=full_name))
    except DjangoValidationError as exc:
        raise ValidationError({"password": exc.messages}) from exc
    try:
        with transaction.atomic():
            user = User.objects.create_user(email=email, password=password, full_name=full_name)
    except IntegrityError as exc:
        raise ValidationError({"email": ["A user with this email already exists."]}) from exc
    send_verification_email(user=user)
    return user


def send_verification_email(*, user: User) -> None:
    """Signed link valid 24 h; bound to the email so changing it invalidates old links."""
    token = signing.dumps({"uid": str(user.pk), "email": user.email}, salt=VERIFY_SALT)
    link = f"{settings.MERCHANT_APP_URL}/verify-email?token={token}"
    transaction.on_commit(
        lambda: send_email.delay(to=user.email, subject="Verify your email", body=f"Verify: {link}")
    )


def verify_email(*, token: str) -> User:
    try:
        data = signing.loads(token, salt=VERIFY_SALT, max_age=VERIFY_MAX_AGE)
    except signing.BadSignature as exc:  # includes SignatureExpired
        raise ApiError("token_invalid", "Invalid or expired verification link.") from exc
    user = User.objects.filter(pk=data["uid"], email=data["email"]).first()
    if user is None:
        raise ApiError("token_invalid", "Invalid or expired verification link.")
    if user.email_verified_at is None:
        user.email_verified_at = timezone.now()
        user.save(update_fields=["email_verified_at", "updated_at"])
    return user


# --- login and lockout -------------------------------------------------------------------


def _lock_keys(email: str, ip: str) -> tuple[str, str]:
    digest = hashlib.sha256(f"{email}|{ip}".encode()).hexdigest()[:32]
    return f"auth:fail:{digest}", f"auth:lock:{digest}"


def login(*, email: str, password: str, ip: str, user_agent: str = "") -> Session:
    """FR-AUTH-06: 5 failures per 15 min per email+IP lock that pair for 15 min."""
    email = normalize_email(email)
    fail_key, lock_key = _lock_keys(email, ip)
    # Unlock time stored as a value (not only the TTL) so the rule is testable with freezegun.
    unlock_at = cache.get(lock_key)
    if unlock_at and unlock_at > time.time():
        raise Throttled(wait=unlock_at - time.time(), detail="Too many failed logins. Try again later.")

    user = authenticate(username=email, password=password)
    if not isinstance(user, User):
        cache.add(fail_key, 0, LOGIN_LOCK_SECONDS)
        if cache.incr(fail_key) >= LOGIN_MAX_FAILURES:
            cache.set(lock_key, time.time() + LOGIN_LOCK_SECONDS, LOGIN_LOCK_SECONDS)
            cache.delete(fail_key)
        audit.record(action="auth.login_failed", changes={"email": email}, ip=ip, user_agent=user_agent)
        raise AuthenticationFailed("Invalid email or password.", code="invalid_credentials")

    cache.delete(fail_key)
    user.last_login = timezone.now()
    user.save(update_fields=["last_login"])
    audit.record(action="auth.login", actor=user, ip=ip, user_agent=user_agent)
    return issue_session(user=user)


# --- refresh-token families --------------------------------------------------------------


def issue_session(*, user: User, family: uuid.UUID | None = None) -> Session:
    refresh = RefreshToken.for_user(user)
    fam = family or uuid.uuid7()
    refresh["fam"] = str(fam)
    refresh["typ"] = IssuedRefreshToken.UserType.USER
    IssuedRefreshToken.objects.create(
        jti=refresh["jti"],
        family=fam,
        subject_id=user.pk,
        expires_at=datetime_from_epoch(refresh["exp"]),
    )
    return Session(user=user, refresh=str(refresh), access=str(refresh.access_token))


def _decode_refresh(raw: str) -> RefreshToken:
    try:
        return RefreshToken(raw)  # type: ignore[arg-type]  # simplejwt accepts str at runtime
    except TokenError as exc:
        raise AuthenticationFailed("Invalid or expired refresh token.", code="token_invalid") from exc


def rotate_refresh_token(*, raw: str) -> Session:
    """FR-AUTH-03: every refresh returns a new token; replaying a used one revokes the family."""
    token = _decode_refresh(raw)
    now = timezone.now()
    with transaction.atomic():
        record = IssuedRefreshToken.objects.select_for_update().filter(jti=token["jti"]).first()
        if record is None or record.revoked_at is not None:
            raise AuthenticationFailed("Invalid or expired refresh token.", code="token_invalid")
        reused = record.used_at is not None
        if reused:
            IssuedRefreshToken.objects.filter(family=record.family, revoked_at=None).update(revoked_at=now)
        else:
            user = User.objects.filter(pk=record.subject_id, is_active=True).first()
            if user is None:
                raise AuthenticationFailed("Invalid or expired refresh token.", code="token_invalid")
            record.used_at = now
            record.save(update_fields=["used_at"])
            session = issue_session(user=user, family=record.family)
    # Raised after commit so the family revocation is kept.
    if reused:
        raise AuthenticationFailed("Refresh token reuse detected; please log in again.", code="token_reused")
    return session


def logout(*, raw: str | None) -> None:
    """Revoke the presented token's family. Unknown or expired tokens are ignored."""
    if not raw:
        return
    try:
        token = RefreshToken(raw)  # type: ignore[arg-type]
    except TokenError:
        return
    IssuedRefreshToken.objects.filter(family=token["fam"], revoked_at=None).update(revoked_at=timezone.now())
    audit.record(action="auth.logout", actor_id=token["user_id"])


def revoke_all_sessions(*, user: User) -> None:
    IssuedRefreshToken.objects.filter(subject_id=user.pk, revoked_at=None).update(revoked_at=timezone.now())


# --- password reset ----------------------------------------------------------------------


def request_password_reset(*, email: str) -> None:
    """Always succeeds so the endpoint cannot be used to discover accounts."""
    user = User.objects.filter(email=normalize_email(email), is_active=True).first()
    if user is None:
        return
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    link = f"{settings.MERCHANT_APP_URL}/reset-password?uid={uid}&token={token}"
    send_email.delay(to=user.email, subject="Reset your password", body=f"Reset: {link}")


def confirm_password_reset(*, uid: str, token: str, new_password: str) -> None:
    """FR-AUTH-05: link valid 1 h (PASSWORD_RESET_TIMEOUT); single use because the token
    hashes the current password; every session is revoked.

    Outstanding access tokens die too: CHECK_REVOKE_TOKEN ties them to the password hash.
    """
    invalid = ApiError("token_invalid", "Invalid or expired reset link.")
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(uid)), is_active=True)
    except (ValueError, DjangoValidationError, User.DoesNotExist) as exc:
        raise invalid from exc
    if not default_token_generator.check_token(user, token):
        raise invalid
    try:
        validate_password(new_password, user=user)
    except DjangoValidationError as exc:
        raise ValidationError({"new_password": exc.messages}) from exc
    with transaction.atomic():
        user.set_password(new_password)
        user.save(update_fields=["password", "updated_at"])
        revoke_all_sessions(user=user)
        audit.record(action="auth.password_reset", actor=user, target=user)
