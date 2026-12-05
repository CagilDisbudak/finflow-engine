"""``GET/PATCH /auth/me`` (user + synthetic profile). / Mevcut kullanıcı ve sentetik profil."""

from __future__ import annotations

import pytest

from tests.helpers import audit_payloads
from users.models import CustomerProfile, User

ME = "/api/v1/auth/me"


@pytest.mark.django_db
def test_get_me_returns_user_and_profile(client_for):
    client, user = client_for("CUSTOMER", email="me@example.test", phone="+905551112233")
    response = client.get(ME)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(user.id)
    assert body["email"] == "me@example.test"
    assert body["role"] == "CUSTOMER"
    assert body["profile"] == {"date_of_birth": None, "address_line": "", "city": "", "country": "",
                               "kyc_status": "SIMULATED_VERIFIED"}
    assert "password" not in body


@pytest.mark.django_db
def test_staff_without_profile_gets_null_profile(client_for):
    client, _ = client_for("AUDITOR")
    assert client.get(ME).json()["profile"] is None


@pytest.mark.django_db
def test_patch_me_updates_user_and_profile_and_audits_field_names_only(client_for):
    client, user = client_for("CUSTOMER")
    response = client.patch(ME, {
        "first_name": "Zeynep",
        "preferred_language": "tr",
        "phone": "+905559998877",
        "profile": {"date_of_birth": "1990-05-17", "address_line": "1 Synthetic St", "city": "Istanbul",
                    "country": "TR"},
        "role": "ADMIN",  # ignored / yok sayılır
        "email": "hijack@example.test",  # ignored / yok sayılır
    }, format="json")
    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["first_name"] == "Zeynep"
    assert body["preferred_language"] == "tr"
    assert body["profile"]["city"] == "Istanbul"
    assert body["profile"]["date_of_birth"] == "1990-05-17"

    user.refresh_from_db()
    assert user.role == "CUSTOMER"
    assert user.email != "hijack@example.test"
    [audit] = audit_payloads("user.profile.update")
    assert sorted(audit["details"]["fields"]) == sorted([
        "first_name", "phone", "preferred_language", "profile.date_of_birth", "profile.address_line",
        "profile.city", "profile.country"])
    assert "Istanbul" not in str(audit)  # personal values are not audited


@pytest.mark.django_db
def test_patch_me_without_changes_writes_no_audit(client_for):
    client, _ = client_for("CUSTOMER", first_name="Same")
    assert client.patch(ME, {"first_name": "Same"}, format="json").status_code == 200
    assert audit_payloads("user.profile.update") == []


@pytest.mark.django_db
def test_staff_can_create_profile_via_patch(client_for):
    client, user = client_for("OPERATOR")
    response = client.patch(ME, {"profile": {"city": "Ankara"}}, format="json")
    assert response.status_code == 200
    assert CustomerProfile.objects.get(user=user).city == "Ankara"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "body",
    [
        {"profile": {"date_of_birth": "2999-01-01"}},
        {"profile": {"date_of_birth": "1800-01-01"}},
        {"preferred_language": "fr"},
        {"phone": "abc"},
    ],
)
def test_patch_me_validation(client_for, body):
    client, _ = client_for("CUSTOMER")
    response = client.patch(ME, body, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"


@pytest.mark.django_db
def test_deactivated_user_token_cannot_use_me(client_for):
    client, user = client_for("CUSTOMER")
    User.objects.filter(pk=user.pk).update(is_active=False)
    assert client.get(ME).status_code == 401
    assert client.patch(ME, {"first_name": "X"}, format="json").status_code == 401
