"""List/detail authorization and filters, internal API, health probes. / Liste, detay, iç API, sağlık uçları."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from payment_service.db import SessionLocal
from payment_service.models import Payment
from tests.conftest import INTERNAL_TOKEN
from tests.integration.support import FakeOrchestrator, headers, new_key, seed_account


def transfer(client: TestClient, src, dst, amount: str = "10.00", description: str | None = None) -> dict:
    body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": amount, "currency": "USD"}
    if description:
        body["description"] = description
    resp = client.post("/api/v1/payments/transfers", json=body, headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    return resp.json()


@pytest.fixture
def world(client: TestClient):
    alice, alice2 = seed_account(), None
    alice2 = seed_account(alice.customer_id, account_type="WALLET")
    bob, carol = seed_account(), seed_account()
    p1 = transfer(client, alice, bob, "10.00", "Rent December")
    p2 = transfer(client, bob, alice2, "20.00", "Dinner")       # incoming to alice's wallet
    p3 = transfer(client, carol, bob, "30.00", "Unrelated")     # alice not involved
    return {"alice": alice, "bob": bob, "carol": carol, "p1": p1, "p2": p2, "p3": p3}


def ids(resp) -> list[str]:
    return [item["id"] for item in resp.json()["items"]]


def test_customer_sees_initiated_and_incoming_payments_only(client: TestClient, world) -> None:
    resp = client.get("/api/v1/payments", headers=headers(world["alice"].customer_id))
    assert resp.status_code == 200
    assert set(ids(resp)) == {world["p1"]["id"], world["p2"]["id"]}
    page = resp.json()
    assert (page["page"], page["page_size"], page["total"], page["total_pages"]) == (1, 20, 2, 1)
    assert set(ids(client.get("/api/v1/payments", headers=headers(world["carol"].customer_id)))) == {world["p3"]["id"]}
    assert ids(client.get("/api/v1/payments", headers=headers(uuid.uuid4()))) == []


@pytest.mark.parametrize("role", ["OPERATOR", "AUDITOR", "FRAUD_ANALYST", "ADMIN"])
def test_staff_see_everything(client: TestClient, world, role: str) -> None:
    resp = client.get("/api/v1/payments", headers=headers(uuid.uuid4(), role))
    assert resp.json()["total"] == 3
    detail = client.get(f"/api/v1/payments/{world['p3']['id']}", headers=headers(uuid.uuid4(), role))
    assert detail.status_code == 200


def test_filters_search_ordering_and_pagination(client: TestClient, world, orchestrator: FakeOrchestrator) -> None:
    staff = headers(uuid.uuid4(), "OPERATOR")
    orchestrator.complete(world["p1"]["id"])
    assert ids(client.get("/api/v1/payments?status=COMPLETED", headers=staff)) == [world["p1"]["id"]]
    assert len(ids(client.get("/api/v1/payments?status=created,completed", headers=staff))) == 3
    wallet_id = world["p2"]["destination_account_id"]
    assert ids(client.get(f"/api/v1/payments?account_id={wallet_id}", headers=staff)) == [world["p2"]["id"]]
    assert ids(client.get(f"/api/v1/payments?initiator_id={world['carol'].customer_id}", headers=staff)) == [
        world["p3"]["id"]]
    assert ids(client.get("/api/v1/payments?search=rent", headers=staff)) == [world["p1"]["id"]]
    assert ids(client.get(f"/api/v1/payments?search={world['p2']['id'][:8]}", headers=staff)) == [world["p2"]["id"]]
    assert ids(client.get("/api/v1/payments?search=100%25", headers=staff)) == []  # LIKE wildcards escaped
    assert ids(client.get("/api/v1/payments?payment_type=DEPOSIT", headers=staff)) == []
    by_amount = ids(client.get("/api/v1/payments?ordering=amount", headers=staff))
    assert by_amount == [world["p1"]["id"], world["p2"]["id"], world["p3"]["id"]]
    assert ids(client.get("/api/v1/payments", headers=staff)) == list(reversed(by_amount))  # -created_at default
    page2 = client.get("/api/v1/payments?ordering=amount&page=2&page_size=2", headers=staff).json()
    assert [i["id"] for i in page2["items"]] == [world["p3"]["id"]] and page2["total_pages"] == 2


def test_date_filters(client: TestClient, world) -> None:
    staff = headers(uuid.uuid4(), "OPERATOR")
    with SessionLocal.begin() as session:
        session.execute(update(Payment).where(Payment.id == uuid.UUID(world["p3"]["id"]))
                        .values(created_at=datetime(2026, 1, 15, 12, tzinfo=UTC)))
    assert ids(client.get("/api/v1/payments?date_from=2026-01-01&date_to=2026-01-15", headers=staff)) == [
        world["p3"]["id"]]
    assert ids(client.get("/api/v1/payments?date_to=2026-01-14", headers=staff)) == []
    since = (datetime.now(UTC) - timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    assert len(ids(client.get("/api/v1/payments", params={"date_from": since}, headers=staff))) == 2


@pytest.mark.parametrize("query", ["status=NOPE", "ordering=password", "date_from=yesterday", "page_size=101",
                                   "payment_type=CASH", "page=0"])
def test_invalid_list_parameters(client: TestClient, query: str) -> None:
    resp = client.get(f"/api/v1/payments?{query}", headers=headers(uuid.uuid4(), "OPERATOR"))
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_detail_includes_history_and_hides_foreign_payments(client: TestClient, world,
                                                            orchestrator: FakeOrchestrator) -> None:
    pid = world["p1"]["id"]
    orchestrator.advance(pid, "VALIDATING", "FRAUD_CHECK")
    resp = client.get(f"/api/v1/payments/{pid}", headers=headers(world["bob"].customer_id))  # recipient
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "FRAUD_CHECK"
    assert [h["to_status"] for h in data["status_history"]] == ["CREATED", "VALIDATING", "FRAUD_CHECK"]
    assert data["status_history"][0]["from_status"] is None
    assert data["status_history"][0]["actor"] == f"customer:{world['alice'].customer_id}"
    assert client.get(f"/api/v1/payments/{pid}", headers=headers(world["carol"].customer_id)).status_code == 404
    assert client.get(f"/api/v1/payments/{uuid.uuid4()}", headers=headers(uuid.uuid4(), "ADMIN")).status_code == 404
    assert client.get("/api/v1/payments/not-a-uuid", headers=headers(uuid.uuid4(), "ADMIN")).status_code == 400
    assert client.get(f"/api/v1/payments/{pid}").status_code == 401


# ------------------------------------------------------------------ internal API


def internal(token: str = INTERNAL_TOKEN) -> dict[str, str]:
    return {"X-Internal-Token": token}


def test_internal_endpoints_require_the_token(client: TestClient) -> None:
    for path in ("/internal/v1/payments/pending", "/internal/v1/payments/completed", "/internal/v1/outbox/stats"):
        assert client.get(path).status_code == 403
        assert client.get(path, headers=internal("wrong")).status_code == 403


def test_internal_pending_completed_and_outbox_stats(client: TestClient, world,
                                                     orchestrator: FakeOrchestrator) -> None:
    orchestrator.complete(world["p1"]["id"])
    orchestrator.advance(world["p2"]["id"], "VALIDATING")
    alice = world["alice"]
    scheduled = client.post("/api/v1/payments/transfers", json={
        "source_account_id": str(alice.account_id), "destination_account_id": str(world["bob"].account_id),
        "amount": "1.00", "currency": "USD", "scheduled_for": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
        headers=headers(alice.customer_id, key=new_key())).json()

    pending = client.get("/internal/v1/payments/pending?older_than_seconds=0", headers=internal()).json()
    assert {i["payment_id"] for i in pending["items"]} == {world["p2"]["id"], world["p3"]["id"]}
    assert scheduled["id"] not in {i["payment_id"] for i in pending["items"]}  # not dispatched yet
    assert pending["count"] == 2 and pending["items"][0]["age_seconds"] >= 0
    assert client.get("/internal/v1/payments/pending", headers=internal()).json()["items"] == []  # default 300 s

    completed = client.get("/internal/v1/payments/completed", headers=internal()).json()["items"]
    assert completed == [{"payment_id": world["p1"]["id"], "payment_type": "TRANSFER", "status": "COMPLETED",
                          "ledger_reference": f"PAY-{world['p1']['id']}", "amount": "10.00", "currency": "USD",
                          "completed_at": completed[0]["completed_at"]}]
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    assert client.get("/internal/v1/payments/completed", params={"since": future},
                      headers=internal()).json()["items"] == []
    assert client.get("/internal/v1/payments/completed?since=garbage", headers=internal()).status_code == 400
    naive = client.get("/internal/v1/payments/completed?since=2020-01-01T00:00:00", headers=internal())
    assert len(naive.json()["items"]) == 1

    stats = client.get("/internal/v1/outbox/stats", headers=internal()).json()
    assert stats["service"] == "payment-service" and stats["pending"] > 0 and stats["published"] == 0


def test_reversing_payment_is_pending_by_last_change(client: TestClient, world,
                                                     orchestrator: FakeOrchestrator) -> None:
    pid = world["p1"]["id"]
    orchestrator.complete(pid)
    client.post(f"/api/v1/payments/{pid}/reverse", json={"reason": "x"},
                headers=headers(uuid.uuid4(), "OPERATOR", key=new_key()))
    pending = client.get("/internal/v1/payments/pending?older_than_seconds=0", headers=internal()).json()
    assert pid in {i["payment_id"] for i in pending["items"]}
    with SessionLocal.begin() as session:
        session.execute(update(Payment).where(Payment.id == uuid.UUID(pid))
                        .values(created_at=datetime.now(UTC) - timedelta(days=1)))
    pending = client.get("/internal/v1/payments/pending?older_than_seconds=600", headers=internal()).json()
    assert pid not in {i["payment_id"] for i in pending["items"]}  # reversal itself started just now


# ------------------------------------------------------------------ probes


def test_health_metrics_and_openapi(client: TestClient) -> None:
    assert client.get("/health/live").json() == {"status": "ok", "service": "payment-service"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"] == {"database": "ok"}
    assert "finflow_http_requests_total" in client.get("/metrics").text
    spec = client.get("/openapi.json").json()
    assert "/api/v1/payments/transfers" in spec["paths"] and "/api/v1/payments/{payment_id}/refund" in spec["paths"]
    resp = client.get("/health/live", headers={"X-Correlation-ID": "corr-probe-123"})
    assert resp.headers["X-Correlation-ID"] == "corr-probe-123"
