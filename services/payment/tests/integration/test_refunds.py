"""Refunds (FR-PAY-6, INV-13): recipient-only, partial/full, bookkeeping on failure. / İade testleri."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from payment_service.db import SessionLocal
from payment_service.models import Payment
from tests.integration.support import (
    FakeOrchestrator,
    event_types,
    headers,
    load_payment,
    new_key,
    outbox_events,
    seed_account,
)


@pytest.fixture
def completed(client: TestClient, orchestrator: FakeOrchestrator):
    payer, recipient = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers",
                       json={"source_account_id": str(payer.account_id),
                             "destination_account_id": str(recipient.account_id), "amount": "100.00",
                             "currency": "USD"},
                       headers=headers(payer.customer_id, key=new_key()))
    pid = resp.json()["id"]
    orchestrator.complete(pid)
    return pid, payer, recipient


def refund(client: TestClient, pid: str, user: uuid.UUID, amount: str, key: str | None = None, **extra: str):
    return client.post(f"/api/v1/payments/{pid}/refund", json={"amount": amount, **extra},
                       headers=headers(user, key=key or new_key()))


def test_recipient_refund_creates_reverse_direction_refund(client: TestClient, completed) -> None:
    pid, payer, recipient = completed
    resp = refund(client, pid, recipient.customer_id, "40.00", reason="Damaged item")
    assert resp.status_code == 202, resp.text
    data = resp.json()
    assert data["payment_type"] == "REFUND" and data["status"] == "CREATED"
    assert data["source_account_id"] == str(recipient.account_id)
    assert data["destination_account_id"] == str(payer.account_id)
    assert data["original_payment_id"] == pid and data["amount"] == "40.00" and data["description"] == "Damaged item"
    assert data["initiator_id"] == str(recipient.customer_id)
    assert load_payment(pid).refunded_amount == Decimal("40.0000")
    assert event_types(data["id"]) == ["payment.status_changed", "payment.requested", "audit.recorded"]
    [requested] = [e for e in outbox_events("payment.requested") if e.key == data["id"]]
    assert requested.payload["original_payment_id"] == pid and requested.payload["payment_type"] == "REFUND"
    audit = [e for e in outbox_events("audit.recorded") if e.payload["action"] == "payment.refund.create"]
    assert audit[0].payload["details"]["original_payment_id"] == pid


def test_partial_refunds_up_to_the_original_amount(client: TestClient, completed) -> None:
    pid, _, recipient = completed
    assert refund(client, pid, recipient.customer_id, "40.00").status_code == 202
    assert refund(client, pid, recipient.customer_id, "60.00").status_code == 202
    resp = refund(client, pid, recipient.customer_id, "0.01")
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "REFUND_EXCEEDS_ORIGINAL"
    assert error["details"] == {"original_amount": "100.00", "refunded_amount": "100.00",
                                "requested_amount": "0.01", "remaining_amount": "0.00"}
    assert load_payment(pid).refunded_amount == Decimal("100.0000")


def test_single_refund_above_original(client: TestClient, completed) -> None:
    pid, _, recipient = completed
    resp = refund(client, pid, recipient.customer_id, "100.01")
    assert resp.status_code == 422 and resp.json()["error"]["details"]["remaining_amount"] == "100.00"


def test_refund_replay_does_not_double_count(client: TestClient, completed) -> None:
    pid, _, recipient = completed
    key = new_key()
    first = refund(client, pid, recipient.customer_id, "25.00", key=key)
    again = refund(client, pid, recipient.customer_id, "25.00", key=key)
    assert again.headers["Idempotent-Replayed"] == "true" and again.json()["id"] == first.json()["id"]
    assert load_payment(pid).refunded_amount == Decimal("25.0000")
    other = client.post(f"/api/v1/payments/{uuid.uuid4()}/refund", json={"amount": "25.00"},
                        headers=headers(recipient.customer_id, key=key))
    assert other.status_code == 404  # same key, other payment → different operation scope


def test_refund_authorization(client: TestClient, completed) -> None:
    pid, payer, _ = completed
    resp = refund(client, pid, payer.customer_id, "10.00")
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "PERMISSION_DENIED"
    assert refund(client, pid, uuid.uuid4(), "10.00").status_code == 404
    resp = client.post(f"/api/v1/payments/{pid}/refund", json={"amount": "10.00"},
                       headers=headers(uuid.uuid4(), "ADMIN", key=new_key()))
    assert resp.status_code == 403
    assert refund(client, str(uuid.uuid4()), payer.customer_id, "1.00").status_code == 404


def test_only_completed_transfers_can_be_refunded(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    payer, recipient = seed_account(), seed_account()
    resp = client.post("/api/v1/payments/transfers",
                       json={"source_account_id": str(payer.account_id),
                             "destination_account_id": str(recipient.account_id), "amount": "10.00",
                             "currency": "USD"},
                       headers=headers(payer.customer_id, key=new_key()))
    pid = resp.json()["id"]
    orchestrator.advance(pid, "VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING")
    resp = refund(client, pid, recipient.customer_id, "1.00")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "BUSINESS_RULE_VIOLATION"
    assert resp.json()["error"]["details"] == {"status": "PROCESSING"}

    acc = seed_account()
    dep = client.post("/api/v1/payments/deposits",
                      json={"account_id": str(acc.account_id), "amount": "10.00", "currency": "USD"},
                      headers=headers(acc.customer_id, key=new_key()))
    orchestrator.complete(dep.json()["id"])
    resp = refund(client, dep.json()["id"], acc.customer_id, "1.00")
    assert resp.status_code == 422 and "DEPOSIT" in resp.json()["error"]["message"]


def test_refund_requires_active_recipient_account(client: TestClient, completed) -> None:
    pid, _, recipient = completed
    from payment_service.models import AccountDirectoryEntry

    with SessionLocal.begin() as session:
        session.execute(update(AccountDirectoryEntry).where(AccountDirectoryEntry.account_id == recipient.account_id)
                        .values(status="FROZEN"))
    resp = refund(client, pid, recipient.customer_id, "1.00")
    assert resp.status_code == 422 and resp.json()["error"]["code"] == "ACCOUNT_NOT_ACTIVE"
    assert load_payment(pid).refunded_amount == Decimal("0.0000")


@pytest.mark.parametrize(("path", "final_event"), [
    (["VALIDATING", "FAILED"], "payment.rejected"),
    (["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "FAILED"], "payment.failed"),
    (["VALIDATING", "CANCELLED"], "payment.cancelled"),
])
def test_failed_or_cancelled_refund_releases_the_amount(client: TestClient, completed, orchestrator: FakeOrchestrator,
                                                        path: list[str], final_event: str) -> None:
    pid, _, recipient = completed
    r = refund(client, pid, recipient.customer_id, "70.00").json()
    assert load_payment(pid).refunded_amount == Decimal("70.0000")
    orchestrator.advance(r["id"], *path)
    assert load_payment(pid).refunded_amount == Decimal("0.0000")
    assert final_event in event_types(r["id"])
    # The full amount is refundable again. / Tutarın tamamı yeniden iade edilebilir.
    assert refund(client, pid, recipient.customer_id, "100.00").status_code == 202


def test_reversed_refund_releases_the_amount(client: TestClient, completed, orchestrator: FakeOrchestrator) -> None:
    pid, _, recipient = completed
    r = refund(client, pid, recipient.customer_id, "30.00").json()
    orchestrator.complete(r["id"])
    resp = client.post(f"/api/v1/payments/{r['id']}/reverse", json={"reason": "refund issued by mistake"},
                       headers=headers(uuid.uuid4(), "OPERATOR", key=new_key()))
    assert resp.status_code == 202
    assert load_payment(pid).refunded_amount == Decimal("30.0000")  # still in flight
    orchestrator.send(r["id"], "REVERSED")
    assert load_payment(pid).refunded_amount == Decimal("0.0000")


def test_refund_blocks_reversal_until_it_fails(client: TestClient, completed, orchestrator: FakeOrchestrator) -> None:
    pid, _, recipient = completed
    r = refund(client, pid, recipient.customer_id, "10.00").json()
    operator = uuid.uuid4()
    resp = client.post(f"/api/v1/payments/{pid}/reverse", json={"reason": "fraud"},
                       headers=headers(operator, "OPERATOR", key=new_key()))
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert resp.json()["error"]["details"]["refunded_amount"] == "10.00"
    orchestrator.advance(r["id"], "VALIDATING", "FAILED")
    resp = client.post(f"/api/v1/payments/{pid}/reverse", json={"reason": "fraud"},
                       headers=headers(operator, "OPERATOR", key=new_key()))
    assert resp.status_code == 202 and resp.json()["status"] == "REVERSING"


def test_database_check_constraint_guards_inv13(completed) -> None:
    pid, _, _ = completed
    with pytest.raises(IntegrityError, match="ck_payments_refunded_amount"), SessionLocal.begin() as session:
        session.execute(update(Payment).where(Payment.id == uuid.UUID(pid)).values(refunded_amount=Decimal("100.01")))
