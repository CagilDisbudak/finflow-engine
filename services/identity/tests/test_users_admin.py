"""User administration and its RBAC (ADMIN only). / Kullanıcı yönetimi ve rol tabanlı erişim (yalnızca ADMIN)."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

from tests.helpers import STRONG_PASSWORD, audit_payloads
from users.models import User
from users.tokens import issue_token_pair

USERS = "/api/v1/users"
NON_ADMIN_ROLES = ["CUSTOMER", "OPERATOR", "FRAUD_ANALYST", "AUDITOR"]


def staff_payload(**overrides):
    data = {"email": "new.operator@finflow.test", "password": STRONG_PASSWORD, "first_name": "New",
            "last_name": "Operator", "role": "OPERATOR"}
    data.update(overrides)
    return data


@pytest.mark.django_db
@pytest.mark.parametrize("role", NON_ADMIN_ROLES)
def test_non_admins_are_forbidden(client_for, make_user, role):
    client, _ = client_for(role)
    target = make_user()
    for response in (
        client.get(USERS),
        client.post(USERS, staff_payload(), format="json"),
        client.get(f"{USERS}/{target.id}"),
        client.patch(f"{USERS}/{target.id}", {"role": "ADMIN"}, format="json"),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "PERMISSION_DENIED"
    target.refresh_from_db()
    assert target.role == "CUSTOMER"


@pytest.mark.django_db
def test_anonymous_gets_401(api_client):
    response = api_client.get(USERS)
    assert response.status_code == 401
    assert response["WWW-Authenticate"].startswith("Bearer")


@pytest.mark.django_db
def test_admin_lists_users_with_pagination_filters_and_search(client_for, make_user):
    client, _ = client_for("ADMIN", email="root@finflow.test")
    make_user(email="cust.one@example.test", first_name="Selin")
    make_user(email="cust.two@example.test")
    make_user("OPERATOR", email="ops@example.test", is_active=False)

    page = client.get(USERS, {"page_size": 2}).json()
    assert set(page) == {"items", "page", "page_size", "total", "total_pages"}
    assert (page["total"], page["total_pages"], len(page["items"])) == (4, 2, 2)
    assert {"failed_login_count", "locked_until", "last_login"} <= set(page["items"][0])

    assert client.get(USERS, {"role": "OPERATOR"}).json()["total"] == 1
    assert client.get(USERS, {"is_active": "false"}).json()["items"][0]["email"] == "ops@example.test"
    assert client.get(USERS, {"search": "selin"}).json()["items"][0]["email"] == "cust.one@example.test"
    assert client.get(USERS, {"ordering": "email"}).json()["items"][0]["email"] == "cust.one@example.test"
    future = (timezone.now() + timedelta(days=1)).isoformat()
    assert client.get(USERS, {"date_from": future}).json()["total"] == 0
    assert client.get(USERS, {"role": "KING"}).status_code == 400


@pytest.mark.django_db
def test_admin_creates_staff_user(client_for, api_client):
    client, admin = client_for("ADMIN")
    response = client.post(USERS, staff_payload(email="New.Operator@FinFlow.test"), format="json")
    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["role"] == "OPERATOR"
    assert body["email"] == "new.operator@finflow.test"
    [audit] = audit_payloads("user.create")
    assert audit["actor_id"] == str(admin.id)
    assert audit["details"]["role"] == "OPERATOR"

    login = api_client.post("/api/v1/auth/login", {"email": "new.operator@finflow.test",
                                                   "password": STRONG_PASSWORD}, format="json")
    assert login.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("overrides", "status"),
    [
        ({"role": "CUSTOMER"}, 400),
        ({"role": "SUPERUSER"}, 400),
        ({"password": "weak"}, 400),
        ({"email": "bad"}, 400),
    ],
)
def test_staff_creation_validation(client_for, overrides, status):
    client, _ = client_for("ADMIN")
    assert client.post(USERS, staff_payload(**overrides), format="json").status_code == status


@pytest.mark.django_db
def test_staff_creation_duplicate_email_conflict(client_for, make_user):
    client, _ = client_for("ADMIN")
    make_user(email="taken@finflow.test")
    response = client.post(USERS, staff_payload(email="TAKEN@finflow.test"), format="json")
    assert response.status_code == 409


@pytest.mark.django_db
def test_admin_changes_role_and_deactivates_user(client_for, make_user):
    client, _ = client_for("ADMIN")
    target = make_user()
    target_tokens = issue_token_pair(target)

    response = client.patch(f"{USERS}/{target.id}", {"role": "FRAUD_ANALYST"}, format="json")
    assert response.status_code == 200
    assert response.json()["role"] == "FRAUD_ANALYST"

    response = client.patch(f"{USERS}/{target.id}", {"is_active": False}, format="json")
    assert response.status_code == 200
    assert response.json()["is_active"] is False
    # Deactivation revokes outstanding refresh tokens. / Pasifleştirme refresh token'ları iptal eder.
    assert BlacklistedToken.objects.filter(token__user=target).count() == 1
    refresh = client.post("/api/v1/auth/refresh", {"refresh": target_tokens["refresh"]}, format="json")
    assert refresh.status_code == 401

    changes = [p["details"]["changes"] for p in audit_payloads("user.update")]
    assert changes[0]["role"] == {"from": "CUSTOMER", "to": "FRAUD_ANALYST"}
    assert changes[1]["is_active"] == {"from": True, "to": False}
    assert changes[1]["revoked_refresh_tokens"] == 1


@pytest.mark.django_db
def test_admin_unlocks_user_and_no_op_patch_is_not_audited(client_for, make_user):
    client, _ = client_for("ADMIN")
    target = make_user()
    User.objects.filter(pk=target.pk).update(failed_login_count=5,
                                             locked_until=timezone.now() + timedelta(minutes=10))
    body = client.patch(f"{USERS}/{target.id}", {"unlock": True}, format="json").json()
    assert body["locked_until"] is None
    assert body["failed_login_count"] == 0
    assert client.patch(f"{USERS}/{target.id}", {"role": "CUSTOMER"}, format="json").status_code == 200
    assert len(audit_payloads("user.update")) == 1


@pytest.mark.django_db
def test_admin_cannot_demote_or_deactivate_self(client_for):
    client, admin = client_for("ADMIN")
    for body in ({"role": "OPERATOR"}, {"is_active": False}):
        response = client.patch(f"{USERS}/{admin.id}", body, format="json")
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "BUSINESS_RULE_VIOLATION"
    admin.refresh_from_db()
    assert admin.role == "ADMIN"
    assert admin.is_active


@pytest.mark.django_db
def test_admin_detail_and_errors(client_for, make_user):
    client, _ = client_for("ADMIN")
    target = make_user()
    assert client.get(f"{USERS}/{target.id}").json()["id"] == str(target.id)
    missing = client.get(f"{USERS}/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "NOT_FOUND"
    assert client.patch(f"{USERS}/{uuid.uuid4()}", {"role": "ADMIN"}, format="json").status_code == 404
    assert client.patch(f"{USERS}/{target.id}", {}, format="json").status_code == 400


@pytest.mark.django_db
def test_demoted_admin_token_loses_access_immediately(client_for):
    client, admin = client_for("ADMIN")
    assert client.get(USERS).status_code == 200
    User.objects.filter(pk=admin.pk).update(role="OPERATOR")  # token still says ADMIN
    response = client.get(USERS)
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "PERMISSION_DENIED"
