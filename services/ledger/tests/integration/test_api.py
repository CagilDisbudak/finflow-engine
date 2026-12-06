"""Public + internal HTTP API with role and object-level authorization (RS256 test tokens).

Rol ve nesne düzeyi yetkilendirme ile genel + iç HTTP API (RS256 test token'ları).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from finflow_common.auth.testing import make_token
from finflow_common.chaos import Chaos
from finflow_common.events.schemas import Role

from ledger_service.main import app, create_app
from tests.conftest import INTERNAL_TOKEN

STAFF = [Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN]


def auth(user_id=None, role=Role.CUSTOMER) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(user_id or uuid.uuid4(), role)}"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@dataclass
class Scenario:
    alice: uuid.UUID
    bob: uuid.UUID
    alice_acct: str
    bob_acct: str
    deposit: object
    transfer: object
    payment_id: uuid.UUID


@pytest.fixture
def scenario(ledger) -> Scenario:
    alice_acct, alice = ledger.open_account()
    bob_acct, bob = ledger.open_account()
    deposit = ledger.deposit(alice_acct, "300.00")
    pid = uuid.uuid4()
    transfer = ledger.transfer(alice_acct, bob_acct, "120.00", reference=f"PAY-{pid}", payment_id=pid)
    return Scenario(alice, bob, alice_acct, bob_acct, deposit, transfer, pid)


# --------------------------------------------------------------------------------- authentication
def test_requires_authentication(client):
    r = client.get("/api/v1/ledger/entries")
    assert r.status_code == 401 and r.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    r = client.get("/api/v1/ledger/entries", headers={"Authorization": "Bearer not-a-jwt"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_INVALID"
    refresh = make_token(uuid.uuid4(), Role.ADMIN, token_type="refresh")
    assert client.get("/api/v1/ledger/entries", headers={"Authorization": f"Bearer {refresh}"}).status_code == 401
    assert "x-correlation-id" in r.headers


# --------------------------------------------------------------------------------------- entries
def test_customer_sees_only_entries_touching_own_accounts_and_own_lines(client, scenario):
    r = client.get("/api/v1/ledger/entries", headers=auth(scenario.alice), params={"page_size": 100})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2 and {e["id"] for e in body["items"]} == {
        str(scenario.deposit.entry_id), str(scenario.transfer.entry_id)}
    for entry in body["items"]:
        assert [line["account_ref"] for line in entry["lines"]] == [scenario.alice_acct]  # own lines only
    transfer = next(e for e in body["items"] if e["reference"] == scenario.transfer.reference)
    assert transfer["lines"][0]["amount"] == "120.00" and transfer["lines"][0]["direction"] == "DEBIT"
    assert transfer["lines"][0]["balance_after"] == "180.00"

    bob = client.get("/api/v1/ledger/entries", headers=auth(scenario.bob)).json()
    assert [e["reference"] for e in bob["items"]] == [scenario.transfer.reference]
    stranger = client.get("/api/v1/ledger/entries", headers=auth()).json()
    assert stranger["total"] == 0 and stranger["items"] == []


def test_customer_cannot_widen_scope_with_filters(client, scenario):
    # Filtering by someone else's account never leaks their entries. / Başkasının hesabıyla filtreleme sızdırmaz.
    r = client.get("/api/v1/ledger/entries", headers=auth(scenario.bob), params={"account_id": scenario.alice_acct})
    assert [e["reference"] for e in r.json()["items"]] == [scenario.transfer.reference]
    r = client.get("/api/v1/ledger/entries", headers=auth(),
                   params={"reference": scenario.deposit.reference})
    assert r.json()["total"] == 0


def test_entry_detail_object_level_authorization(client, scenario):
    url = f"/api/v1/ledger/entries/{scenario.deposit.entry_id}"
    assert client.get(url, headers=auth(scenario.alice)).status_code == 200
    r = client.get(url, headers=auth(scenario.bob))  # Bob is not on the deposit → 404, no existence leak
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert client.get(f"/api/v1/ledger/entries/{uuid.uuid4()}", headers=auth(scenario.alice)).status_code == 404
    for role in STAFF:
        detail = client.get(url, headers=auth(role=role)).json()
        assert len(detail["lines"]) == 2 and detail["reversed_by_entry_id"] is None


def test_staff_entry_shape_and_filters(client, scenario, ledger, session_factory):
    from ledger_service.services.posting import post_reversal

    with session_factory.begin() as s:
        rev = post_reversal(s, reference=f"REV-{scenario.payment_id}", original_reference=scenario.transfer.reference,
                            payment_id=scenario.payment_id)
    staff = auth(role=Role.OPERATOR)
    r = client.get("/api/v1/ledger/entries", headers=staff, params={"payment_id": str(scenario.payment_id),
                                                                    "ordering": "posted_at"})
    items = r.json()["items"]
    assert [e["entry_type"] for e in items] == ["TRANSFER", "REVERSAL"]
    original, reversal = items
    assert original["reversed_by_entry_id"] == str(rev.entry_id) and reversal["reverses_entry_id"] == original["id"]
    assert set(original) == {"id", "reference", "entry_type", "payment_id", "currency", "description",
                             "reverses_entry_id", "reversed_by_entry_id", "correlation_id", "posted_at", "lines",
                             "shard"}
    assert set(original["lines"][0]) == {"line_no", "account_ref", "ledger_account_id", "direction", "amount",
                                         "currency", "balance_after"}

    by_account = client.get("/api/v1/ledger/entries", headers=staff,
                            params={"account_id": scenario.alice_acct, "entry_type": "DEPOSIT"}).json()
    assert [e["id"] for e in by_account["items"]] == [str(scenario.deposit.entry_id)]
    posted_at = original["posted_at"]
    window = client.get("/api/v1/ledger/entries", headers=staff,
                        params={"date_from": posted_at, "date_to": posted_at, "currency": "usd",
                                "reference": scenario.transfer.reference}).json()
    assert window["total"] == 1
    naive = client.get("/api/v1/ledger/entries", headers=staff,
                       params={"date_to": "2000-01-01T00:00:00", "reference": scenario.transfer.reference}).json()
    assert naive["total"] == 0
    assert client.get("/api/v1/ledger/entries", headers=staff, params={"currency": "XXX"}).status_code == 400
    assert client.get("/api/v1/ledger/entries", headers=staff, params={"entry_type": "LOAN"}).status_code == 400


def test_pagination(client, ledger):
    acct, customer = ledger.open_account()
    for _ in range(5):
        ledger.deposit(acct, "1.00")
    headers = auth(customer)
    page1 = client.get("/api/v1/ledger/entries", headers=headers, params={"page_size": 2}).json()
    page3 = client.get("/api/v1/ledger/entries", headers=headers, params={"page_size": 2, "page": 3}).json()
    assert (page1["total"], page1["total_pages"], len(page1["items"]), page1["page"]) == (5, 3, 2, 1)
    assert len(page3["items"]) == 1
    assert client.get("/api/v1/ledger/entries", headers=headers, params={"page_size": 101}).status_code == 400


# -------------------------------------------------------------------------------------- accounts
def test_ledger_accounts_staff_only(client, scenario):
    r = client.get("/api/v1/ledger/accounts", headers=auth(scenario.alice))
    assert r.status_code == 403 and r.json()["error"]["code"] == "PERMISSION_DENIED"
    for role in STAFF:
        assert client.get("/api/v1/ledger/accounts", headers=auth(role=role)).status_code == 200
    body = client.get("/api/v1/ledger/accounts", headers=auth(role=Role.AUDITOR),
                      params={"customer_id": str(scenario.alice)}).json()
    assert body["total"] == 1
    acct = body["items"][0]
    assert acct["account_ref"] == scenario.alice_acct and acct["balance"] == "180.00"
    assert (acct["account_class"], acct["normal_side"], acct["currency"], acct["allow_negative"]) == (
        "LIABILITY", "CREDIT", "USD", False)
    cash = client.get("/api/v1/ledger/accounts", headers=auth(role=Role.ADMIN),
                      params={"search": "CASH:EU", "account_class": "ASSET", "currency": "EUR"}).json()
    assert [a["account_ref"] for a in cash["items"]] == ["SYSTEM:CASH:EUR"]
    weird = client.get("/api/v1/ledger/accounts", headers=auth(role=Role.ADMIN), params={"search": "%_"}).json()
    assert weird["total"] == 0  # LIKE wildcards are escaped


def test_account_balance_owner_and_staff(client, scenario):
    url = f"/api/v1/ledger/accounts/{scenario.alice_acct}/balance"
    r = client.get(url, headers=auth(scenario.alice))
    assert r.status_code == 200
    assert r.json() == {"account_ref": scenario.alice_acct, "currency": "USD", "balance": "180.00",
                        "total_debits": "120.00", "total_credits": "300.00", "entry_count": 2}
    assert client.get(url, headers=auth(scenario.bob)).status_code == 404
    assert client.get(url, headers=auth(role=Role.FRAUD_ANALYST)).status_code == 200
    cash = client.get("/api/v1/ledger/accounts/SYSTEM:CASH:USD/balance", headers=auth(role=Role.OPERATOR))
    assert cash.status_code == 200 and cash.json()["account_ref"] == "SYSTEM:CASH:USD"
    assert client.get("/api/v1/ledger/accounts/SYSTEM:CASH:USD/balance", headers=auth()).status_code == 404
    assert client.get(f"/api/v1/ledger/accounts/{uuid.uuid4()}/balance",
                      headers=auth(role=Role.ADMIN)).status_code == 404


# --------------------------------------------------------------------------------- trial balance
@pytest.mark.parametrize(("role", "status"), [(Role.CUSTOMER, 403), (Role.FRAUD_ANALYST, 403),
                                              (Role.OPERATOR, 200), (Role.AUDITOR, 200), (Role.ADMIN, 200)])
def test_trial_balance_roles(client, scenario, role, status):
    r = client.get("/api/v1/ledger/trial-balance", headers=auth(role=role))
    assert r.status_code == status
    if status == 200:
        body = r.json()
        assert body["all_balanced"] is True and body["entry_count"] >= 2
        usd = next(c for c in body["currencies"] if c["currency"] == "USD")
        assert usd["total_debits"] == usd["total_credits"] and usd["difference"] == "0.00" and usd["balanced"]
        assert {c["currency"] for c in body["currencies"]} >= {"USD", "EUR", "GBP", "TRY"}


# -------------------------------------------------------------------------------------- internal
def test_internal_endpoints_require_token(client):
    for method, path in [("get", "/internal/v1/trial-balance"), ("get", "/internal/v1/balances"),
                         ("get", "/internal/v1/outbox/stats"), ("post", "/internal/v1/references/check")]:
        r = getattr(client, method)(path, headers={"X-Internal-Token": "wrong"})
        assert r.status_code == 403, path
        # A user JWT is not enough either. / Kullanıcı JWT'si yeterli değildir.
        assert getattr(client, method)(path, headers=auth(role=Role.ADMIN)).status_code == 403


def test_internal_trial_balance_balances_and_references(client, scenario):
    headers = {"X-Internal-Token": INTERNAL_TOKEN}
    tb = client.get("/internal/v1/trial-balance", headers=headers)
    assert tb.status_code == 200 and tb.json()["all_balanced"] is True

    balances = client.get("/internal/v1/balances", headers=headers).json()
    assert balances["mismatched"] == 0 and balances["total"] == len(balances["items"])
    alice = next(i for i in balances["items"] if i["account_ref"] == scenario.alice_acct)
    assert alice == {"account_ref": scenario.alice_acct, "customer_id": str(scenario.alice), "currency": "USD",
                     "balance": "180.00", "computed_balance": "180.00", "matches": True}
    paged = client.get("/internal/v1/balances", headers=headers, params={"page": 2, "page_size": 1}).json()
    assert len(paged["items"]) == 1 and paged["items"][0] == balances["items"][1]

    missing_ref = f"PAY-{uuid.uuid4()}"
    r = client.post("/internal/v1/references/check", headers=headers,
                    json={"references": [scenario.transfer.reference, missing_ref, missing_ref]})
    assert r.status_code == 200 and r.json() == {"missing": [missing_ref]}
    assert client.post("/internal/v1/references/check", headers=headers, json={"references": []}).json() == {
        "missing": []}
    assert client.post("/internal/v1/references/check", headers=headers, json={"refs": []}).status_code == 400

    stats = client.get("/internal/v1/outbox/stats", headers=headers).json()
    assert stats["service"] == "ledger-service" and set(stats) == {
        "service", "pending", "failed", "published", "oldest_pending_age_seconds"}


# ------------------------------------------------------------------------------ health and chaos
def test_health_and_metrics(client):
    assert client.get("/health/live").json() == {"status": "ok", "service": "ledger-service"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"] == {"database": "ok"}
    assert client.get("/metrics").status_code == 200
    assert client.get("/openapi.json").json()["info"]["title"] == "FinFlow Ledger Service"


def test_chaos_unavailable_returns_503_but_keeps_probes_and_internal(scenario):
    class FakeRedis:
        def get(self, key):
            return "1" if key == "chaos:ledger:unavailable" else None

    chaotic = create_app(chaos=Chaos("ledger", client=FakeRedis(), ttl_cache=0))
    with TestClient(chaotic) as c:
        r = c.get("/api/v1/ledger/entries", headers=auth(role=Role.ADMIN))
        assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
        assert c.get("/health/live").status_code == 200
        assert c.get("/internal/v1/trial-balance", headers={"X-Internal-Token": INTERNAL_TOKEN}).status_code == 200


def test_amounts_are_strings_never_floats(client, scenario):
    body = client.get(f"/api/v1/ledger/entries/{scenario.transfer.entry_id}", headers=auth(role=Role.ADMIN)).json()
    for line in body["lines"]:
        assert isinstance(line["amount"], str) and Decimal(line["amount"]) == Decimal("120.00")


def test_entry_listing_has_constant_query_count(ledger, session_factory):
    """No N+1: listing 2 or 20 entries issues the same number of SQL statements. / N+1 sorgu yok."""
    from finflow_common.auth.principal import Principal
    from finflow_common.fastapi_support import PageParams
    from sqlalchemy import event

    from ledger_service import db
    from ledger_service.repositories import EntryFilters
    from ledger_service.services import queries

    acct, customer = ledger.open_account()
    for _ in range(20):
        ledger.deposit(acct, "1.00")

    def count_statements(page_size: int) -> int:
        statements: list[str] = []

        def before(conn, cursor, statement, *args):
            statements.append(statement)

        event.listen(db.engine, "before_cursor_execute", before)
        try:
            with session_factory() as s:
                page = queries.list_entries(s, Principal(user_id=customer, role=Role.CUSTOMER), EntryFilters(),
                                            PageParams(page=1, page_size=page_size))
        finally:
            event.remove(db.engine, "before_cursor_execute", before)
        assert len(page.items) == page_size
        return len(statements)

    assert count_statements(2) == count_statements(20) <= 5
