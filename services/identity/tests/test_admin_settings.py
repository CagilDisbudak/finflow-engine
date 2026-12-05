"""Admin key/value settings (ADMIN only). / Yönetici anahtar/değer ayarları (yalnızca ADMIN)."""

from __future__ import annotations

import pytest

from admin_settings.models import AdminSetting
from tests.helpers import audit_payloads

SETTINGS = "/api/v1/admin/settings"


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["CUSTOMER", "OPERATOR", "FRAUD_ANALYST", "AUDITOR"])
def test_settings_forbidden_for_non_admins(client_for, role):
    client, _ = client_for(role)
    assert client.get(SETTINGS).status_code == 403
    assert client.put(f"{SETTINGS}/maintenance_banner", {"value": {"x": 1}}, format="json").status_code == 403
    assert client.get(f"{SETTINGS}/maintenance_banner").status_code == 403
    assert not AdminSetting.objects.exists()


@pytest.mark.django_db
def test_settings_anonymous_401(api_client):
    assert api_client.get(SETTINGS).status_code == 401


@pytest.mark.django_db
def test_admin_creates_updates_lists_and_reads_settings(client_for):
    client, admin = client_for("ADMIN")
    created = client.put(f"{SETTINGS}/maintenance_banner",
                         {"value": {"enabled": True, "message_en": "Maintenance", "api_key": "s3cr3t"},
                          "description": "Banner shown in the UI"}, format="json")
    assert created.status_code == 201, created.json()
    assert created.json()["updated_by"] == str(admin.id)

    updated = client.put(f"{SETTINGS}/maintenance_banner", {"value": {"enabled": False}}, format="json")
    assert updated.status_code == 200
    assert updated.json()["value"] == {"enabled": False}
    assert updated.json()["description"] == "Banner shown in the UI"  # kept when omitted

    client.put(f"{SETTINGS}/a.first-key", {"value": 3}, format="json")
    listing = client.get(SETTINGS).json()
    assert [item["key"] for item in listing["items"]] == ["a.first-key", "maintenance_banner"]
    assert set(listing["items"][0]) == {"key", "value", "description", "updated_at", "updated_by"}
    assert client.get(f"{SETTINGS}/maintenance_banner").json()["value"] == {"enabled": False}
    assert client.get(f"{SETTINGS}/missing").status_code == 404

    audits = audit_payloads("settings.update")
    assert len(audits) == 3
    assert audits[0]["details"]["new_value"]["api_key"] == "***"  # masked
    assert audits[1]["details"]["previous_value"]["enabled"] is True


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key", "body"),
    [
        ("Bad Key", {"value": 1}),
        ("UPPER", {"value": 1}),
        ("ok_key", {"value": None}),
        ("ok_key", {}),
        ("ok_key", {"value": "x" * 20000}),
        ("x" * 101, {"value": 1}),
    ],
)
def test_settings_validation(client_for, key, body):
    client, _ = client_for("ADMIN")
    response = client.put(f"{SETTINGS}/{key}", body, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"
