"""Registration, validation and password policy. / Kayıt, doğrulama ve parola politikası."""

from __future__ import annotations

import pytest

from identity_service import settings as base_settings
from identity_service.throttling import AuthScopedRateThrottle
from tests.helpers import STRONG_PASSWORD, audit_payloads, outbox_envelopes
from users.models import CustomerProfile, User

REGISTER = "/api/v1/auth/register"


def payload(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "email": "Alice@Example.test",
        "password": STRONG_PASSWORD,
        "first_name": "Alice",
        "last_name": "Doe",
        "phone": "+905551112233",
        "preferred_language": "tr",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


@pytest.mark.django_db
def test_register_creates_customer_with_tokens_profile_and_outbox_events(api_client):
    response = api_client.post(REGISTER, payload(), format="json", HTTP_X_CORRELATION_ID="corr-register-0001")

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["user"]["email"] == "alice@example.test"  # normalised / küçük harfe çevrilir
    assert body["user"]["role"] == "CUSTOMER"
    assert body["user"]["preferred_language"] == "tr"
    assert set(body["tokens"]) == {"access", "refresh", "token_type", "expires_in"}
    assert body["tokens"]["token_type"] == "Bearer"
    assert body["tokens"]["expires_in"] == 900

    user = User.objects.get(email="alice@example.test")
    assert CustomerProfile.objects.get(user=user).kyc_status == "SIMULATED_VERIFIED"
    assert user.password.startswith("pbkdf2_sha256$")
    assert STRONG_PASSWORD not in user.password

    [registered] = outbox_envelopes("customer.registered")
    assert registered.payload["customer_id"] == str(user.id)
    assert registered.payload["role"] == "CUSTOMER"
    assert registered.key == str(user.id)
    assert registered.producer == "identity-service"
    assert registered.correlation_id == "corr-register-0001"

    [audit] = audit_payloads("auth.register")
    assert audit["actor_id"] == str(user.id)
    assert audit["outcome"] == "SUCCESS"
    assert audit["details"]["email"] != "alice@example.test"  # masked / maskelenmiş
    assert audit["ip"] == "127.0.0.1"


@pytest.mark.django_db
def test_register_ignores_requested_role(api_client):
    response = api_client.post(REGISTER, payload(role="ADMIN", is_active=False), format="json")
    assert response.status_code == 201
    user = User.objects.get(email="alice@example.test")
    assert user.role == "CUSTOMER"
    assert user.is_active is True


@pytest.mark.django_db
def test_register_duplicate_email_is_case_insensitive_conflict(api_client):
    assert api_client.post(REGISTER, payload(), format="json").status_code == 201
    response = api_client.post(REGISTER, payload(email="ALICE@example.TEST"), format="json")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert User.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("password", "fragment"),
    [
        ("Sh0rt!pw", "at least 10"),
        ("lowercase1!x", "upper-case"),
        ("UPPERCASE1!X", "lower-case"),
        ("NoDigitsHere!", "digit"),
        ("NoSymbols123A", "symbol"),
        ("Aa1!" + "x" * 130, "128"),
    ],
)
def test_register_enforces_password_policy(api_client, password, fragment):
    response = api_client.post(REGISTER, payload(password=password), format="json")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "VALIDATION_ERROR"
    messages = " ".join(error["details"]["errors"]["password"])
    assert fragment in messages
    assert password not in str(response.json())  # never echoed / parola geri döndürülmez
    assert not User.objects.exists()


@pytest.mark.django_db
def test_register_rejects_password_similar_to_email(api_client):
    response = api_client.post(REGISTER, payload(email="maximilian@example.test", password="Maximilian!1"),
                               format="json")
    assert response.status_code == 400


@pytest.mark.django_db
@pytest.mark.parametrize(
    "overrides",
    [
        {"email": "not-an-email"},
        {"phone": "12-ab"},
        {"preferred_language": "de"},
        {"first_name": None},
        {"last_name": "x" * 101},
        {"email": None},
    ],
)
def test_register_validation_errors(api_client, overrides):
    response = api_client.post(REGISTER, payload(**overrides), format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.django_db
def test_register_phone_and_language_are_optional(api_client):
    response = api_client.post(REGISTER, payload(phone=None, preferred_language=None), format="json")
    assert response.status_code == 201
    assert response.json()["user"]["preferred_language"] == "en"


@pytest.mark.django_db
def test_register_is_throttled(api_client, monkeypatch):
    monkeypatch.setattr(AuthScopedRateThrottle, "THROTTLE_RATES", {"auth_register": "2/min"})
    responses = [api_client.post(REGISTER, payload(email=f"u{i}@example.test"), format="json") for i in range(3)]
    assert [r.status_code for r in responses] == [201, 201, 429]
    assert responses[2].json()["error"]["code"] == "RATE_LIMITED"
    assert int(responses[2]["Retry-After"]) > 0


@pytest.mark.django_db
def test_throttle_can_be_disabled(api_client, monkeypatch, settings):
    settings.THROTTLE_ENABLED = False
    monkeypatch.setattr(AuthScopedRateThrottle, "THROTTLE_RATES", {"auth_register": "1/min"})
    codes = [api_client.post(REGISTER, payload(email=f"v{i}@example.test"), format="json").status_code
             for i in range(2)]
    assert codes == [201, 201]


def test_pbkdf2_is_the_default_hasher_in_service_settings():
    assert base_settings.PASSWORD_HASHERS[0] == "django.contrib.auth.hashers.PBKDF2PasswordHasher"
