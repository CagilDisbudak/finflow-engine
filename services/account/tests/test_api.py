"""Public API (``/api/v1/accounts``): roles, object-level authorization, lifecycle rules, response shapes.

Genel API: roller, nesne düzeyi yetkilendirme, yaşam döngüsü kuralları, yanıt biçimleri.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from account_helpers import create_account, credit_cmd, outbox_envelopes, refresh, release_cmd, reserve_cmd
from django.utils import timezone
from finflow_common.auth.testing import make_token
from finflow_common.events.schemas import Role
from rest_framework.test import APIClient

from accounts import account_numbers
from accounts.models import Account
from accounts.services import funds, lifecycle

pytestmark = pytest.mark.django_db

BASE = "/api/v1/accounts"
STAFF = [Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN]
D = Decimal


def assert_error(response, status: int, code: str) -> dict:  # noqa: ANN001
    assert response.status_code == status, response.content
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details", "correlation_id"}
    assert body["error"]["code"] == code
    assert body["error"]["correlation_id"]
    return body["error"]


# --------------------------------------------------------------------------------------- authentication
def test_missing_token_is_401() -> None:
    assert_error(APIClient().get(BASE), 401, "AUTHENTICATION_REQUIRED")


def test_invalid_and_expired_tokens_are_401() -> None:
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer not-a-jwt")
    assert_error(client.get(BASE), 401, "TOKEN_INVALID")
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uuid.uuid4(), Role.CUSTOMER, ttl=-60)}")
    assert_error(client.get(BASE), 401, "TOKEN_EXPIRED")
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uuid.uuid4(), Role.CUSTOMER, token_type='refresh')}")
    assert_error(client.get(BASE), 401, "TOKEN_INVALID")


def test_correlation_id_is_echoed(client_for) -> None:  # noqa: ANN001
    response = client_for().get(BASE, HTTP_X_CORRELATION_ID="corr-echo-123456")
    assert response["X-Correlation-ID"] == "corr-echo-123456"


# ------------------------------------------------------------------------------------------- create
def test_customer_opens_account_with_events_and_audit(client_for) -> None:  # noqa: ANN001
    customer = uuid.uuid4()
    response = client_for(customer, Role.CUSTOMER).post(
        BASE, {"account_type": "WALLET", "currency": "eur", "nickname": " Travel "}, format="json",
        HTTP_X_FORWARDED_FOR="10.1.2.3, 10.0.0.1", HTTP_X_CORRELATION_ID="corr-create-0001",
    )
    assert response.status_code == 201, response.content
    body = response.json()
    assert body["customer_id"] == str(customer)
    assert (body["account_type"], body["currency"], body["nickname"], body["status"]) == (
        "WALLET", "EUR", "Travel", "ACTIVE")
    assert body["available_balance"] == "0.00" and body["reserved_balance"] == "0.00"
    assert body["overdraft_limit"] == "0.00" and body["closed_at"] is None
    groups = body["account_number"].split(" ")
    assert [len(g) for g in groups] == [4, 4, 4, 4, 4] and groups[0].startswith("FF")
    assert account_numbers.is_valid(body["account_number"])

    account = Account.objects.get(pk=body["id"])
    assert account.account_number == body["account_number"].replace(" ", "")
    assert account.holder_initials == "A.D."

    [created] = outbox_envelopes("account.created")
    assert created.key == body["id"] and created.producer == "account-service"
    assert created.correlation_id == "corr-create-0001"
    assert created.payload["account_number"] == account.account_number
    assert created.payload["overdraft_limit"] == "0.00" and created.payload["account_type"] == "WALLET"
    [audit] = outbox_envelopes("audit.recorded")
    assert audit.payload["action"] == "account.create" and audit.payload["actor_id"] == str(customer)
    assert audit.payload["resource_id"] == body["id"] and audit.payload["ip"] == "10.1.2.3"
    assert audit.payload["details"]["account_number"].endswith(account.account_number[-4:])
    assert "*" in audit.payload["details"]["account_number"]  # masked in the audit trail


def test_create_defaults_and_overdraft_policy(client_for, settings) -> None:  # noqa: ANN001
    settings.OVERDRAFT_LIMITS = {"CHECKING": "250.00", "SAVINGS": "999", "WALLET": "999"}
    client = client_for()
    checking = client.post(BASE, {"currency": "USD"}, format="json").json()
    assert checking["account_type"] == "CHECKING" and checking["overdraft_limit"] == "250.00"
    savings = client.post(BASE, {"currency": "USD", "account_type": "SAVINGS"}, format="json").json()
    assert savings["overdraft_limit"] == "0.00"  # only checking accounts may overdraw


@pytest.mark.parametrize("role", STAFF)
def test_staff_cannot_open_accounts(client_for, role: Role) -> None:  # noqa: ANN001
    assert_error(client_for(role=role).post(BASE, {"currency": "USD"}, format="json"), 403, "PERMISSION_DENIED")


@pytest.mark.parametrize("payload", [{"currency": "JPY"}, {}, {"currency": "USD", "account_type": "LOAN"},
                                     {"currency": "USD", "nickname": "x" * 65}])
def test_create_validation_errors(client_for, payload: dict) -> None:  # noqa: ANN001
    error = assert_error(client_for().post(BASE, payload, format="json"), 400, "VALIDATION_ERROR")
    assert "errors" in error["details"]


def test_malformed_json_is_400(client_for) -> None:  # noqa: ANN001
    response = client_for().post(BASE, "{not json", content_type="application/json")
    assert_error(response, 400, "VALIDATION_ERROR")


def test_account_number_collision_is_retried(client_for, monkeypatch) -> None:  # noqa: ANN001
    existing = create_account()
    fresh = account_numbers.generate_account_number()
    numbers = iter([existing.account_number, existing.account_number, fresh])
    monkeypatch.setattr(lifecycle, "generate_account_number", lambda: next(numbers))
    response = client_for().post(BASE, {"currency": "USD"}, format="json")
    assert response.status_code == 201
    assert response.json()["account_number"].replace(" ", "") == fresh


def test_account_number_allocation_gives_up_after_max_attempts(client_for, monkeypatch) -> None:  # noqa: ANN001
    existing = create_account()
    monkeypatch.setattr(lifecycle, "generate_account_number", lambda: existing.account_number)
    assert_error(client_for().post(BASE, {"currency": "USD"}, format="json"), 409, "CONFLICT")
    assert not outbox_envelopes()


# --------------------------------------------------------------------------------------- list / read
def test_customer_lists_only_own_accounts_with_standard_pagination(client_for) -> None:  # noqa: ANN001
    me = uuid.uuid4()
    mine = [create_account(me, nickname=f"acc{i}") for i in range(3)]
    create_account()  # someone else's
    body = client_for(me).get(BASE, {"page_size": 2}).json()
    assert set(body) == {"items", "page", "page_size", "total", "total_pages"}
    assert (body["page"], body["page_size"], body["total"], body["total_pages"]) == (1, 2, 3, 2)
    assert [i["id"] for i in body["items"]] == [str(a.id) for a in mine[:2]]
    page2 = client_for(me).get(BASE, {"page_size": 2, "page": 2}).json()
    assert [i["id"] for i in page2["items"]] == [str(mine[2].id)]
    # customer_id filter cannot widen a customer's scope
    other = client_for(me).get(BASE, {"customer_id": str(uuid.uuid4())}).json()
    assert other["total"] == 0


def test_page_size_is_capped_and_bad_page_is_404(client_for) -> None:  # noqa: ANN001
    me = uuid.uuid4()
    create_account(me)
    assert client_for(me).get(BASE, {"page_size": 1000}).json()["page_size"] == 100
    assert_error(client_for(me).get(BASE, {"page": 9}), 404, "NOT_FOUND")


@pytest.mark.parametrize("role", STAFF)
def test_staff_list_every_account_and_filter_by_customer(client_for, role: Role) -> None:  # noqa: ANN001
    alice, bob = uuid.uuid4(), uuid.uuid4()
    create_account(alice), create_account(alice), create_account(bob)
    client = client_for(role=role)
    assert client.get(BASE).json()["total"] == 3
    assert client.get(BASE, {"customer_id": str(alice)}).json()["total"] == 2


def test_list_filters_search_and_ordering(client_for) -> None:  # noqa: ANN001
    me = uuid.uuid4()
    usd = create_account(me, currency="USD", nickname="Main", available="10")
    eur = create_account(me, currency="EUR", account_type="WALLET", nickname="Holiday", available="99")
    frozen = create_account(me, currency="USD", status="FROZEN", nickname="Old", available="50")
    client = client_for(me)

    def ids(**params: str) -> list[str]:
        response = client.get(BASE, params)
        assert response.status_code == 200, response.content
        return [item["id"] for item in response.json()["items"]]

    assert ids(currency="eur") == [str(eur.id)]
    assert ids(account_type="WALLET") == [str(eur.id)]
    assert ids(status="FROZEN") == [str(frozen.id)]
    assert ids(search="holi") == [str(eur.id)]
    assert ids(search=account_numbers.format_grouped(usd.account_number)[:9]) == [str(usd.id)]
    assert ids(search=str(frozen.id)) == [str(frozen.id)]
    assert len(ids(search="   ")) == 3
    assert ids(ordering="-available_balance") == [str(eur.id), str(frozen.id), str(usd.id)]
    assert len(ids(date_from=(timezone.now() - timedelta(hours=1)).isoformat())) == 3
    assert ids(date_to=(timezone.now() - timedelta(hours=1)).isoformat()) == []
    assert_error(client.get(BASE, {"status": "SLEEPING"}), 400, "VALIDATION_ERROR")


def test_owner_reads_detail_other_customer_gets_404(client_for) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner, available="12.5")
    body = client_for(owner).get(f"{BASE}/{account.id}").json()
    assert body["id"] == str(account.id) and body["available_balance"] == "12.50"
    assert_error(client_for(uuid.uuid4()).get(f"{BASE}/{account.id}"), 404, "NOT_FOUND")
    assert_error(client_for(owner).get(f"{BASE}/{uuid.uuid4()}"), 404, "NOT_FOUND")
    assert client_for(owner).get(f"{BASE}/{account.id}/").status_code == 200  # trailing slash tolerated


def test_non_uuid_path_returns_standard_404_body(client_for) -> None:  # noqa: ANN001
    assert_error(client_for().get(f"{BASE}/not-a-uuid"), 404, "NOT_FOUND")
    assert_error(client_for().get("/api/v1/nothing-here"), 404, "NOT_FOUND")


@pytest.mark.parametrize("role", STAFF)
def test_staff_read_any_account(client_for, role: Role) -> None:  # noqa: ANN001
    account = create_account()
    assert client_for(role=role).get(f"{BASE}/{account.id}").status_code == 200
    assert client_for(role=role).get(f"{BASE}/{account.id}/balance").status_code == 200


def test_balance_endpoint(client_for) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner, available="1000")
    funds.reserve_funds(reserve_cmd(account, "250.00"))
    body = client_for(owner).get(f"{BASE}/{account.id}/balance").json()
    assert body == {
        "account_id": str(account.id), "currency": "USD", "available_balance": "750.00",
        "reserved_balance": "250.00", "total_balance": "1000.00", "as_of": body["as_of"],
    }
    assert body["as_of"]
    assert_error(client_for().get(f"{BASE}/{account.id}/balance"), 404, "NOT_FOUND")


def test_transactions_are_paginated_newest_first_and_filterable(client_for) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner, available="0")
    funds.credit_funds(credit_cmd(account, "100.00", operation_id="dep-a"))
    funds.reserve_funds(reserve_cmd(account, "30.00", operation_id="op-b"))
    funds.release_funds(release_cmd("op-b"))
    client = client_for(owner)
    body = client.get(f"{BASE}/{account.id}/transactions").json()
    assert set(body) == {"items", "page", "page_size", "total", "total_pages"} and body["total"] == 3
    assert [m["movement_type"] for m in body["items"]] == ["RELEASE", "RESERVE", "CREDIT"]
    reserve = body["items"][1]
    assert set(reserve) == {"id", "account_id", "payment_id", "operation_id", "movement_type", "available_delta",
                            "reserved_delta", "available_after", "reserved_after", "created_at"}
    assert (reserve["available_delta"], reserve["reserved_delta"]) == ("-30.00", "30.00")
    assert (reserve["available_after"], reserve["reserved_after"]) == ("70.00", "30.00")
    assert reserve["account_id"] == str(account.id) and reserve["operation_id"] == "op-b"

    assert client.get(f"{BASE}/{account.id}/transactions", {"movement_type": "CREDIT"}).json()["total"] == 1
    assert client.get(f"{BASE}/{account.id}/transactions", {"operation_id": "op-b"}).json()["total"] == 2
    future = (timezone.now() + timedelta(days=1)).isoformat()
    assert client.get(f"{BASE}/{account.id}/transactions", {"date_from": future}).json()["total"] == 0
    assert client.get(f"{BASE}/{account.id}/transactions", {"date_to": future}).json()["total"] == 3
    assert client.get(f"{BASE}/{account.id}/transactions", {"page_size": 1}).json()["total_pages"] == 3
    assert_error(client.get(f"{BASE}/{account.id}/transactions", {"date_from": "yesterday"}), 400,
                 "VALIDATION_ERROR")
    assert_error(client_for().get(f"{BASE}/{account.id}/transactions"), 404, "NOT_FOUND")


# ---------------------------------------------------------------------------------- freeze / unfreeze
@pytest.mark.parametrize("role", [Role.OPERATOR, Role.ADMIN])
def test_operator_freezes_and_unfreezes_with_events(client_for, role: Role) -> None:  # noqa: ANN001
    staff_id = uuid.uuid4()
    account = create_account()
    client = client_for(staff_id, role)
    response = client.post(f"{BASE}/{account.id}/freeze", {"reason": "suspicious activity"}, format="json")
    assert response.status_code == 200 and response.json()["status"] == "FROZEN"
    response = client.post(f"{BASE}/{account.id}/unfreeze", format="json")
    assert response.status_code == 200 and response.json()["status"] == "ACTIVE"

    frozen, unfrozen = outbox_envelopes("account.status_changed")
    assert (frozen.payload["from_status"], frozen.payload["to_status"]) == ("ACTIVE", "FROZEN")
    assert frozen.payload["reason"] == "suspicious activity" and frozen.payload["changed_by"] == str(staff_id)
    assert frozen.key == str(account.id)
    assert (unfrozen.payload["from_status"], unfrozen.payload["to_status"]) == ("FROZEN", "ACTIVE")
    actions = [e.payload["action"] for e in outbox_envelopes("audit.recorded")]
    assert actions == ["account.freeze", "account.unfreeze"]
    assert refresh(account).version == 2


@pytest.mark.parametrize("role", [Role.CUSTOMER, Role.FRAUD_ANALYST, Role.AUDITOR])
def test_freeze_requires_operator_or_admin(client_for, role: Role) -> None:  # noqa: ANN001
    account = create_account()
    user = account.customer_id if role == Role.CUSTOMER else uuid.uuid4()
    assert_error(client_for(user, role).post(f"{BASE}/{account.id}/freeze", format="json"), 403, "PERMISSION_DENIED")
    assert_error(client_for(user, role).post(f"{BASE}/{account.id}/unfreeze", format="json"), 403,
                 "PERMISSION_DENIED")
    assert refresh(account).status == "ACTIVE" and not outbox_envelopes()


def test_invalid_freeze_transitions_are_409(client_for) -> None:  # noqa: ANN001
    client = client_for(role=Role.OPERATOR)
    frozen, active, closed = create_account(status="FROZEN"), create_account(), create_account(status="CLOSED")
    assert_error(client.post(f"{BASE}/{frozen.id}/freeze", format="json"), 409, "INVALID_STATE_TRANSITION")
    assert_error(client.post(f"{BASE}/{active.id}/unfreeze", format="json"), 409, "INVALID_STATE_TRANSITION")
    assert_error(client.post(f"{BASE}/{closed.id}/freeze", format="json"), 409, "INVALID_STATE_TRANSITION")
    assert_error(client.post(f"{BASE}/{uuid.uuid4()}/freeze", format="json"), 404, "NOT_FOUND")
    assert_error(client.post(f"{BASE}/{active.id}/freeze", {"reason": "x" * 501}, format="json"), 400,
                 "VALIDATION_ERROR")


# --------------------------------------------------------------------------------------------- close
def test_owner_closes_zero_balance_account(client_for) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner)
    response = client_for(owner).post(f"{BASE}/{account.id}/close", {"reason": "not needed"}, format="json")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "CLOSED" and body["closed_at"] is not None
    [event] = outbox_envelopes("account.status_changed")
    assert (event.payload["to_status"], event.payload["changed_by"]) == ("CLOSED", str(owner))
    [audit] = outbox_envelopes("audit.recorded")
    assert audit.payload["action"] == "account.close"
    assert_error(client_for(owner).post(f"{BASE}/{account.id}/close", format="json"), 409, "INVALID_STATE_TRANSITION")


@pytest.mark.parametrize("available,reserved", [("0.01", "0"), ("0", "5.00"), ("-3.00", "0")])
def test_close_requires_both_balances_zero(client_for, available: str, reserved: str) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner, available=available, reserved=reserved, overdraft="10")
    error = assert_error(client_for(owner).post(f"{BASE}/{account.id}/close", format="json"), 422,
                         "BUSINESS_RULE_VIOLATION")
    assert set(error["details"]) == {"available_balance", "reserved_balance"}
    assert refresh(account).status == "ACTIVE" and not outbox_envelopes()


def test_close_permissions(client_for) -> None:  # noqa: ANN001
    account = create_account()
    assert_error(client_for().post(f"{BASE}/{account.id}/close", format="json"), 404, "NOT_FOUND")
    for role in (Role.FRAUD_ANALYST, Role.AUDITOR):
        assert_error(client_for(role=role).post(f"{BASE}/{account.id}/close", format="json"), 403,
                     "PERMISSION_DENIED")
    assert client_for(role=Role.ADMIN).post(f"{BASE}/{account.id}/close", format="json").status_code == 200


def test_frozen_account_can_be_closed_by_staff_only(client_for) -> None:  # noqa: ANN001
    owner = uuid.uuid4()
    account = create_account(owner, status="FROZEN")
    assert_error(client_for(owner).post(f"{BASE}/{account.id}/close", format="json"), 422, "ACCOUNT_NOT_ACTIVE")
    response = client_for(role=Role.OPERATOR).post(f"{BASE}/{account.id}/close", format="json")
    assert response.status_code == 200 and response.json()["status"] == "CLOSED"


def test_closed_account_rejects_reservations_and_credits() -> None:
    account = create_account(status="CLOSED")
    assert funds.reserve_funds(reserve_cmd(account, "1.00")).payload.reason_code == "ACCOUNT_NOT_ACTIVE"
    assert funds.credit_funds(credit_cmd(account, "1.00")).payload.reason_code == "ACCOUNT_CLOSED"


# -------------------------------------------------------------------------------------------- lookup
def test_customer_looks_up_beneficiary_without_balances(client_for) -> None:  # noqa: ANN001
    target = create_account(account_type="WALLET", currency="TRY", available="5000")
    Account.objects.filter(pk=target.pk).update(holder_initials="J.S.")
    grouped = account_numbers.format_grouped(target.account_number)
    response = client_for().get(f"{BASE}/lookup", {"account_number": grouped.lower()})
    assert response.status_code == 200, response.content
    assert response.json() == {"account_id": str(target.id), "account_type": "WALLET", "currency": "TRY",
                               "holder_initials": "J.S.", "status": "ACTIVE"}


def test_lookup_errors(client_for) -> None:  # noqa: ANN001
    client = client_for()
    assert_error(client.get(f"{BASE}/lookup"), 400, "VALIDATION_ERROR")
    assert_error(client.get(f"{BASE}/lookup", {"account_number": "FF00 1234"}), 400, "VALIDATION_ERROR")
    unknown = account_numbers.generate_account_number()
    assert_error(client.get(f"{BASE}/lookup", {"account_number": unknown}), 404, "NOT_FOUND")
    assert_error(client_for(role=Role.OPERATOR).get(f"{BASE}/lookup", {"account_number": unknown}), 403,
                 "PERMISSION_DENIED")


def test_initials_from_email() -> None:
    assert lifecycle.initials_from_email("alice.doe@example.test") == "A.D."
    assert lifecycle.initials_from_email("bob@example.test") == "B."
    assert lifecycle.initials_from_email("a.b.c.d@x.test") == "A.B.C."
    assert lifecycle.initials_from_email("42_x@example.test") == "X."
    assert lifecycle.initials_from_email(None) == ""
    assert lifecycle.initials_from_email("no-at-sign") == ""


def test_overdraft_limit_for_types(settings) -> None:  # noqa: ANN001
    settings.OVERDRAFT_LIMITS = {"CHECKING": "100.50"}
    assert lifecycle.overdraft_limit_for("CHECKING") == D("100.50")
    assert lifecycle.overdraft_limit_for("WALLET") == D("0")


def test_service_layer_enforces_roles_independently_of_views() -> None:
    from finflow_common.auth.principal import Principal
    from finflow_common.errors import ApiError

    account = create_account()
    operator = Principal(user_id=uuid.uuid4(), role=Role.OPERATOR)
    auditor = Principal(user_id=uuid.uuid4(), role=Role.AUDITOR)
    with pytest.raises(ApiError) as exc:
        lifecycle.create_account(operator, account_type="CHECKING", currency="USD")
    assert exc.value.code == "PERMISSION_DENIED"
    with pytest.raises(ApiError) as exc:
        lifecycle.change_status(auditor, account.id, "freeze")
    assert exc.value.code == "PERMISSION_DENIED"


def test_unrelated_integrity_errors_are_not_swallowed_by_number_retry(monkeypatch) -> None:  # noqa: ANN001
    from django.db import IntegrityError

    def broken_create(**kwargs: object) -> None:
        raise IntegrityError("violates check constraint ck_accounts_currency")

    monkeypatch.setattr(Account.objects, "create", broken_create)
    with pytest.raises(IntegrityError):
        lifecycle._insert_account(customer_id=uuid.uuid4(), account_type="CHECKING", currency="USD")


# ------------------------------------------------------------------------------------------- tenants
def test_accounts_open_in_an_allowed_tenant(client_for, settings) -> None:  # noqa: ANN001
    """Legal entities of the group (ADR-0015): default first tenant, only listed tenants, carried in the event.
    Grup şirketleri: varsayılan ilk kiracı, yalnızca listelenenler, olayda taşınır."""
    settings.TENANTS = ["finflow", "acme"]
    client = client_for(uuid.uuid4(), Role.CUSTOMER)
    assert client.get(f"{BASE}/tenants").json() == {"items": ["finflow", "acme"], "default": "finflow"}
    default = client.post(BASE, {"currency": "USD"}, format="json")
    acme = client.post(BASE, {"currency": "USD", "tenant": "acme"}, format="json")
    assert (default.json()["tenant"], acme.json()["tenant"]) == ("finflow", "acme")
    assert sorted(e.payload["tenant"] for e in outbox_envelopes("account.created")) == ["acme", "finflow"]
    bad = client.post(BASE, {"currency": "USD", "tenant": "nobody"}, format="json")
    assert bad.status_code == 400
