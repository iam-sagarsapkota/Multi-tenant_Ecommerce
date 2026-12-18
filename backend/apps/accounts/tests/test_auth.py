"""FR-AUTH-01..06 for platform users."""

import re
from datetime import timedelta

import pytest
from django.core import mail
from django.utils import timezone
from freezegun import freeze_time

from apps.accounts.api.views import CSRF_COOKIE, CSRF_HEADER, REFRESH_COOKIE
from apps.accounts.models import IssuedRefreshToken, User

from .factories import PASSWORD, UserFactory

pytestmark = pytest.mark.django_db
AUTH = "/api/v1/auth"


def login(api, email, password=PASSWORD):
    return api.post(f"{AUTH}/login/", {"email": email, "password": password}, format="json")


def refresh(api):
    return api.post(f"{AUTH}/refresh/", HTTP_X_REFRESH_CSRF=api.cookies[CSRF_COOKIE].value)


def bearer(access):
    return {"HTTP_AUTHORIZATION": f"Bearer {access}"}


# FR-AUTH-01 / 02 ---------------------------------------------------------------------------


def test_register_creates_user_and_emails_verification_link(api, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        resp = api.post(
            f"{AUTH}/register/",
            {"email": "Owner@Shop.NP", "password": "a-long-pass-123", "full_name": "Ram"},
            format="json",
        )
    assert resp.status_code == 201, resp.json()
    assert resp.json()["email"] == "owner@shop.np"
    assert resp.json()["email_verified"] is False
    assert User.objects.get(email="owner@shop.np").password.startswith("md5$")  # hashed (fast test hasher)
    assert len(mail.outbox) == 1 and "verify-email?token=" in mail.outbox[0].body


@pytest.mark.parametrize("password", ["short1234", "password123", "1234567890123"])
def test_register_rejects_weak_passwords(api, password):
    resp = api.post(
        f"{AUTH}/register/", {"email": "a@b.np", "password": password, "full_name": "A"}, format="json"
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "validation_error"
    assert "password" in resp.json()["error"]["details"]


def test_register_rejects_duplicate_email_case_insensitively(api):
    UserFactory(email="taken@shop.np")
    resp = api.post(
        f"{AUTH}/register/",
        {"email": "TAKEN@shop.np", "password": "a-long-pass-123", "full_name": "A"},
        format="json",
    )
    assert resp.status_code == 400
    assert "email" in resp.json()["error"]["details"]


def _verify_token(api, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        api.post(
            f"{AUTH}/register/",
            {"email": "v@shop.np", "password": "a-long-pass-123", "full_name": "V"},
            format="json",
        )
    return re.search(r"token=(\S+)", mail.outbox[-1].body).group(1)


def test_verify_email_marks_user_verified(api, django_capture_on_commit_callbacks):
    token = _verify_token(api, django_capture_on_commit_callbacks)
    resp = api.post(f"{AUTH}/verify-email/", {"token": token}, format="json")
    assert resp.status_code == 200
    assert resp.json()["email_verified"] is True


def test_verify_email_link_expires_after_24h(api, django_capture_on_commit_callbacks):
    token = _verify_token(api, django_capture_on_commit_callbacks)
    with freeze_time(timezone.now() + timedelta(hours=24, minutes=1)):
        resp = api.post(f"{AUTH}/verify-email/", {"token": token}, format="json")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "token_invalid"


def test_verify_email_rejects_tampered_token(api):
    resp = api.post(f"{AUTH}/verify-email/", {"token": "abc:def:ghi"}, format="json")
    assert resp.json()["error"]["code"] == "token_invalid"


# FR-AUTH-03 / 04 ---------------------------------------------------------------------------


def test_login_returns_access_in_body_and_refresh_in_httponly_cookie(api, settings):
    settings.AUTH_COOKIE_SECURE = True
    user = UserFactory()
    resp = login(api, user.email.upper())
    assert resp.status_code == 200
    assert resp.json()["user"]["id"] == str(user.pk)
    cookie = resp.cookies[REFRESH_COOKIE]
    assert cookie["httponly"] and cookie["secure"] and cookie["samesite"] == "Lax"
    assert cookie["path"] == "/api/v1/auth/"
    assert "refresh" not in resp.json()
    me = api.get(f"{AUTH}/me/", **bearer(resp.json()["access"]))
    assert me.status_code == 200 and me.json()["email"] == user.email


def test_wrong_password_is_401_with_error_format(api):
    user = UserFactory()
    resp = login(api, user.email, "wrong-password-1")
    assert resp.status_code == 401
    body = resp.json()["error"]
    assert body["code"] == "invalid_credentials"
    assert body["request_id"] == resp["X-Request-ID"]


def test_access_token_expires_after_15_minutes(api):
    user = UserFactory()
    access = login(api, user.email).json()["access"]
    with freeze_time(timezone.now() + timedelta(minutes=16)):
        assert api.get(f"{AUTH}/me/", **bearer(access)).status_code == 401


def test_refresh_rotates_token(api):
    user = UserFactory()
    login(api, user.email)
    first = api.cookies[REFRESH_COOKIE].value
    resp = refresh(api)
    assert resp.status_code == 200
    assert api.cookies[REFRESH_COOKIE].value != first
    assert api.get(f"{AUTH}/me/", **bearer(resp.json()["access"])).status_code == 200


def test_reusing_a_rotated_refresh_token_revokes_the_family(api):
    user = UserFactory()
    login(api, user.email)
    stolen = api.cookies[REFRESH_COOKIE].value
    refresh(api)
    legit = api.cookies[REFRESH_COOKIE].value

    api.cookies[REFRESH_COOKIE] = stolen
    resp = refresh(api)
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "token_reused"

    api.cookies[REFRESH_COOKIE] = legit
    assert refresh(api).status_code == 401
    assert not IssuedRefreshToken.objects.filter(revoked_at=None).exists()


def test_refresh_token_expires_after_7_days(api):
    user = UserFactory()
    login(api, user.email)
    with freeze_time(timezone.now() + timedelta(days=7, minutes=1)):
        assert refresh(api).status_code == 401


def test_refresh_requires_csrf_header(api):
    login(api, UserFactory().email)
    resp = api.post(f"{AUTH}/refresh/")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "csrf_failed"
    resp = api.post(f"{AUTH}/refresh/", HTTP_X_REFRESH_CSRF="wrong")
    assert resp.status_code == 403
    assert CSRF_HEADER == "X-Refresh-CSRF"


def test_logout_revokes_refresh_token(api):
    login(api, UserFactory().email)
    token = api.cookies[REFRESH_COOKIE].value
    csrf = api.cookies[CSRF_COOKIE].value
    assert api.post(f"{AUTH}/logout/").status_code == 204
    api.cookies[REFRESH_COOKIE] = token
    api.cookies[CSRF_COOKIE] = csrf
    assert refresh(api).status_code == 401


def test_inactive_user_cannot_refresh(api):
    user = UserFactory()
    login(api, user.email)
    User.objects.filter(pk=user.pk).update(is_active=False)
    assert refresh(api).status_code == 401


# FR-AUTH-05 ---------------------------------------------------------------------------------


def _reset_link(api, email):
    assert api.post(f"{AUTH}/password-reset/", {"email": email}, format="json").status_code == 202
    m = re.search(r"uid=(\S+)&token=(\S+)", mail.outbox[-1].body)
    return m.group(1), m.group(2)


def test_password_reset_changes_password_and_revokes_every_session(api):
    user = UserFactory()
    access = login(api, user.email).json()["access"]
    uid, token = _reset_link(api, user.email)

    resp = api.post(
        f"{AUTH}/password-reset/confirm/",
        {"uid": uid, "token": token, "new_password": "brand-new-pass-77"},
        format="json",
    )
    assert resp.status_code == 204
    assert refresh(api).status_code == 401  # refresh token revoked
    assert api.get(f"{AUTH}/me/", **bearer(access)).status_code == 401  # access token dead too
    assert login(api, user.email, "brand-new-pass-77").status_code == 200

    # Single use.
    again = api.post(
        f"{AUTH}/password-reset/confirm/",
        {"uid": uid, "token": token, "new_password": "another-pass-88"},
        format="json",
    )
    assert again.status_code == 400 and again.json()["error"]["code"] == "token_invalid"


def test_password_reset_link_expires_after_1h(api):
    user = UserFactory()
    uid, token = _reset_link(api, user.email)
    with freeze_time(timezone.now() + timedelta(hours=1, minutes=1)):
        resp = api.post(
            f"{AUTH}/password-reset/confirm/",
            {"uid": uid, "token": token, "new_password": "brand-new-pass-77"},
            format="json",
        )
    assert resp.status_code == 400


def test_password_reset_for_unknown_email_looks_identical(api):
    resp = api.post(f"{AUTH}/password-reset/", {"email": "nobody@shop.np"}, format="json")
    assert resp.status_code == 202 and mail.outbox == []


def test_password_reset_rejects_garbage_uid(api):
    resp = api.post(
        f"{AUTH}/password-reset/confirm/",
        {"uid": "!!!", "token": "x", "new_password": "brand-new-pass-77"},
        format="json",
    )
    assert resp.status_code == 400


# FR-AUTH-06 ---------------------------------------------------------------------------------


def test_five_failures_lock_the_email_ip_pair_for_15_minutes(api):
    user = UserFactory()
    for _ in range(5):
        assert login(api, user.email, "wrong-password-1").status_code == 401
    locked = login(api, user.email)  # even the right password is refused
    assert locked.status_code == 429
    assert locked.json()["error"]["details"]["retry_after"] > 800

    with freeze_time(timezone.now() + timedelta(minutes=16)):
        assert login(api, user.email).status_code == 200


def test_lockout_is_per_ip(api):
    user = UserFactory()
    for _ in range(5):
        login(api, user.email, "wrong-password-1")
    resp = api.post(
        f"{AUTH}/login/",
        {"email": user.email, "password": PASSWORD},
        format="json",
        REMOTE_ADDR="10.0.0.9",
    )
    assert resp.status_code == 200


def test_success_resets_failure_counter(api):
    user = UserFactory()
    for _ in range(4):
        login(api, user.email, "wrong-password-1")
    assert login(api, user.email).status_code == 200
    for _ in range(4):
        login(api, user.email, "wrong-password-1")
    assert login(api, user.email).status_code == 200


def test_auth_endpoints_are_rate_limited(api):
    codes = [
        api.post(f"{AUTH}/password-reset/", {"email": "x@y.np"}, format="json").status_code for _ in range(11)
    ]
    assert codes[-1] == 429
