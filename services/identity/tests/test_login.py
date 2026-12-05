"""Login success/failure, uniform errors and lockout. / Giriş başarı/başarısızlık, tek tip hata ve kilitleme."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone

from tests.helpers import STRONG_PASSWORD, audit_payloads
from users.models import User

LOGIN = "/api/v1/auth/login"


def login(client, email, password=STRONG_PASSWORD, **extra):
    return client.post(LOGIN, {"email": email, "password": password}, format="json", **extra)


@pytest.mark.django_db
def test_login_success_returns_user_and_tokens(api_client, make_user):
    user = make_user(email="bob@example.test")
    response = login(api_client, "BOB@example.test")
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["user"]["id"] == str(user.id)
    assert body["tokens"]["access"]
    assert body["tokens"]["refresh"]
    user.refresh_from_db()
    assert user.last_login is not None
    [audit] = audit_payloads("auth.login")
    assert audit["outcome"] == "SUCCESS"
    assert audit["actor_id"] == str(user.id)


@pytest.mark.django_db
def test_wrong_password_and_unknown_email_get_identical_answers(api_client, make_user):
    make_user(email="carol@example.test")
    wrong = login(api_client, "carol@example.test", "Wr0ng!password")
    unknown = login(api_client, "nobody@example.test")
    malformed = login(api_client, "not an email")
    for response in (wrong, unknown, malformed):
        assert response.status_code == 401
        assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
        assert response.json()["error"]["message"] == "Invalid email or password"
    reasons = sorted(p["details"]["reason"] for p in audit_payloads("auth.login"))
    assert reasons == ["INVALID_PASSWORD", "UNKNOWN_EMAIL", "UNKNOWN_EMAIL"]
    assert all(p["outcome"] == "FAILURE" for p in audit_payloads("auth.login"))


@pytest.mark.django_db
def test_inactive_user_cannot_login(api_client, make_user):
    make_user(email="dave@example.test", is_active=False)
    response = login(api_client, "dave@example.test")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "INVALID_CREDENTIALS"
    [audit] = audit_payloads("auth.login")
    assert audit["outcome"] == "DENIED"
    assert audit["details"]["reason"] == "ACCOUNT_INACTIVE"


@pytest.mark.django_db
def test_lockout_after_five_failures_for_fifteen_minutes(api_client, make_user):
    user = make_user(email="eve@example.test")
    for attempt in range(1, 6):
        response = login(api_client, "eve@example.test", "Wr0ng!password")
        assert response.status_code == 401, attempt
    user.refresh_from_db()
    assert user.failed_login_count == 5
    assert user.locked_until is not None
    assert timedelta(minutes=14) < user.locked_until - timezone.now() <= timedelta(minutes=15)

    # Even the correct password is refused while locked. / Kilitliyken doğru parola da reddedilir.
    locked = login(api_client, "eve@example.test")
    assert locked.status_code == 403
    assert locked.json()["error"]["code"] == "ACCOUNT_LOCKED"
    assert locked.json()["error"]["details"]["locked_until"]
    user.refresh_from_db()
    assert user.failed_login_count == 5  # no growth while locked

    [lockout] = audit_payloads("auth.lockout")
    assert lockout["outcome"] == "DENIED"
    assert lockout["resource_id"] == str(user.id)
    assert any(p["details"].get("reason") == "ACCOUNT_LOCKED" for p in audit_payloads("auth.login"))


@pytest.mark.django_db
def test_lock_expires_and_success_resets_counter(api_client, make_user):
    user = make_user(email="frank@example.test")
    User.objects.filter(pk=user.pk).update(failed_login_count=5,
                                           locked_until=timezone.now() - timedelta(seconds=1))
    response = login(api_client, "frank@example.test")
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.failed_login_count == 0
    assert user.locked_until is None


@pytest.mark.django_db
def test_expired_lock_starts_a_fresh_failure_window(api_client, make_user):
    user = make_user(email="gina@example.test")
    User.objects.filter(pk=user.pk).update(failed_login_count=5,
                                           locked_until=timezone.now() - timedelta(seconds=1))
    assert login(api_client, "gina@example.test", "Wr0ng!password").status_code == 401
    user.refresh_from_db()
    assert user.failed_login_count == 1
    assert user.locked_until is None


@pytest.mark.django_db
def test_successful_login_resets_failed_counter(api_client, make_user):
    user = make_user(email="hank@example.test")
    for _ in range(3):
        login(api_client, "hank@example.test", "Wr0ng!password")
    assert login(api_client, "hank@example.test").status_code == 200
    user.refresh_from_db()
    assert user.failed_login_count == 0


@pytest.mark.django_db
def test_login_validation_error_for_missing_fields(api_client):
    response = api_client.post(LOGIN, {"email": "x@example.test"}, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.django_db
def test_password_whitespace_is_significant(api_client, make_user):
    make_user(email="ivy@example.test")
    assert login(api_client, "ivy@example.test", f" {STRONG_PASSWORD} ").status_code == 401


@pytest.mark.django_db
def test_audit_ip_uses_gateway_appended_forwarded_for(api_client, make_user):
    make_user(email="jo@example.test")
    login(api_client, "jo@example.test", HTTP_X_FORWARDED_FOR="6.6.6.6, 10.1.2.3")
    [audit] = audit_payloads("auth.login")
    assert audit["ip"] == "10.1.2.3"  # right-most hop, appended by our gateway / gateway'in eklediği değer
