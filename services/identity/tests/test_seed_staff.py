"""``seed_staff`` management command. / ``seed_staff`` yönetim komutu."""

from __future__ import annotations

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from tests.helpers import audit_payloads
from users.models import User

DEMO_PASSWORD = "Demo!Passw0rd"
EXPECTED = {
    "admin@finflow.local": "ADMIN",
    "operator@finflow.local": "OPERATOR",
    "analyst@finflow.local": "FRAUD_ANALYST",
    "auditor@finflow.local": "AUDITOR",
}


@pytest.mark.django_db
def test_refuses_without_demo_password(monkeypatch):
    monkeypatch.delenv("DEMO_USER_PASSWORD", raising=False)
    with pytest.raises(CommandError, match="DEMO_USER_PASSWORD"):
        call_command("seed_staff")
    assert not User.objects.exists()


@pytest.mark.django_db
def test_refuses_weak_demo_password(monkeypatch):
    monkeypatch.setenv("DEMO_USER_PASSWORD", "demo")
    with pytest.raises(CommandError, match="password policy"):
        call_command("seed_staff")


@pytest.mark.django_db
def test_seed_is_idempotent(monkeypatch, api_client):
    monkeypatch.setenv("DEMO_USER_PASSWORD", DEMO_PASSWORD)
    call_command("seed_staff", stdout=io.StringIO())
    assert dict(User.objects.values_list("email", "role")) == EXPECTED
    ids = set(User.objects.values_list("id", flat=True))

    out = io.StringIO()
    call_command("seed_staff", stdout=out)
    assert set(User.objects.values_list("id", flat=True)) == ids
    assert "0 created" in out.getvalue()
    assert len(audit_payloads("user.create")) == 4

    response = api_client.post("/api/v1/auth/login", {"email": "admin@finflow.local", "password": DEMO_PASSWORD},
                               format="json")
    assert response.status_code == 200
    assert response.json()["user"]["role"] == "ADMIN"


@pytest.mark.django_db
def test_existing_password_kept_unless_reset_requested(monkeypatch):
    monkeypatch.setenv("DEMO_USER_PASSWORD", DEMO_PASSWORD)
    call_command("seed_staff", stdout=io.StringIO())
    monkeypatch.setenv("DEMO_USER_PASSWORD", "Another!Passw0rd")
    call_command("seed_staff", stdout=io.StringIO())
    assert User.objects.get(email="auditor@finflow.local").check_password(DEMO_PASSWORD)

    call_command("seed_staff", "--reset-password", stdout=io.StringIO())
    assert User.objects.get(email="auditor@finflow.local").check_password("Another!Passw0rd")
    assert len(audit_payloads("user.password_reset")) == 4
