"""Cancellation (ARCHITECTURE §5) and reversal rules. / İptal ve ters kayıt kuralları."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from finflow_common.events.schemas import PaymentReversalRequested
from tests.integration.support import (
    FakeOrchestrator,
    event_types,
    headers,
    history,
    load_payment,
    new_key,
    outbox_events,
    seed_account,
)


def create(client: TestClient, *, scheduled: bool = False, amount: str = "50.00"):
    src, dst = seed_account(), seed_account()
    body = {"source_account_id": str(src.account_id), "destination_account_id": str(dst.account_id),
            "amount": amount, "currency": "USD"}
    if scheduled:
        body["scheduled_for"] = (datetime.now(UTC) + timedelta(days=2)).isoformat()
    resp = client.post("/api/v1/payments/transfers", json=body, headers=headers(src.customer_id, key=new_key()))
    assert resp.status_code == 202, resp.text
    return resp.json()["id"], src, dst


def cancel(client: TestClient, pid: str, user: uuid.UUID, role: str = "CUSTOMER", reason: str | None = "changed mind"):
    return client.post(f"/api/v1/payments/{pid}/cancel", json={"reason": reason} if reason else None,
                       headers=headers(user, role))


# ------------------------------------------------------------------ cancellation


def test_cancel_scheduled_payment_directly(client: TestClient) -> None:
    pid, src, _ = create(client, scheduled=True)
    resp = cancel(client, pid, src.customer_id)
    assert resp.status_code == 200 and resp.json()["status"] == "CANCELLED"
    assert event_types(pid) == ["payment.status_changed", "audit.recorded", "payment.status_changed",
                                "payment.cancelled", "audit.recorded"]
    last = history(pid)[-1]
    assert (last.from_status, last.to_status, last.reason_code, last.reason) == (
        "CREATED", "CANCELLED", "CANCELLED_BY_INITIATOR", "changed mind")
    assert outbox_events("audit.recorded")[-1].payload["details"]["mode"] == "CANCELLED"
    # Idempotent: cancelling again is a 200 no-op. / Tekrar iptal etkisizdir.
    again = cancel(client, pid, src.customer_id)
    assert again.status_code == 200 and len(outbox_events("payment.cancelled")) == 1


@pytest.mark.parametrize("path", [[], ["VALIDATING"], ["VALIDATING", "FRAUD_CHECK"],
                                  ["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED"]])
def test_in_flight_payment_gets_cancellation_requested(client: TestClient, orchestrator: FakeOrchestrator,
                                                       path: list[str]) -> None:
    pid, src, _ = create(client)
    orchestrator.advance(pid, *path)
    resp = cancel(client, pid, src.customer_id)
    assert resp.status_code == 202, resp.text
    assert resp.json()["cancellation_requested"] is True
    assert resp.json()["status"] == (path[-1] if path else "CREATED")
    [requested] = outbox_events("payment.cancellation_requested")
    assert requested.payload == {"payment_id": pid, "requested_by": str(src.customer_id), "reason": "changed mind"}
    again = cancel(client, pid, src.customer_id)
    assert again.status_code == 202 and len(outbox_events("payment.cancellation_requested")) == 1
    # The orchestrator then cancels at the next step boundary. / Orkestratör bir sonraki adımda iptal eder.
    orchestrator.send(pid, "CANCELLED", reason_code="CANCELLED_BY_REQUEST")
    assert load_payment(pid).status == "CANCELLED"


@pytest.mark.parametrize("path", [["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING"],
                                  ["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED"],
                                  ["VALIDATING", "FAILED"]])
def test_processing_and_later_are_not_cancellable(client: TestClient, orchestrator: FakeOrchestrator,
                                                  path: list[str]) -> None:
    pid, src, _ = create(client)
    orchestrator.advance(pid, *path)
    resp = cancel(client, pid, src.customer_id, reason=None)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "PAYMENT_NOT_CANCELLABLE"
    assert resp.json()["error"]["details"] == {"status": path[-1]}


def test_cancel_authorization(client: TestClient) -> None:
    pid, _, dst = create(client, scheduled=True)
    assert cancel(client, pid, uuid.uuid4()).status_code == 404  # stranger: no existence leak
    resp = cancel(client, pid, dst.customer_id)  # recipient can see it but cannot cancel
    assert resp.status_code == 403
    for role in ("AUDITOR", "FRAUD_ANALYST"):
        assert cancel(client, pid, uuid.uuid4(), role).status_code == 403
    resp = cancel(client, pid, uuid.uuid4(), "OPERATOR")
    assert resp.status_code == 200 and history(pid)[-1].reason_code == "CANCELLED_BY_OPERATOR"
    assert cancel(client, str(uuid.uuid4()), uuid.uuid4(), "ADMIN").status_code == 404


# ------------------------------------------------------------------ reversal


def reverse(client: TestClient, pid: str, user: uuid.UUID | None = None, role: str = "OPERATOR",
            key: str | None = None, reason: str = "customer dispute"):
    return client.post(f"/api/v1/payments/{pid}/reverse", json={"reason": reason},
                       headers=headers(user or uuid.uuid4(), role, key=key or new_key()))


@pytest.mark.parametrize("role", ["OPERATOR", "ADMIN"])
def test_reverse_completed_payment(client: TestClient, orchestrator: FakeOrchestrator, role: str) -> None:
    pid, _, _ = create(client)
    orchestrator.complete(pid)
    staff = uuid.uuid4()
    key = new_key()
    resp = reverse(client, pid, staff, role, key=key)
    assert resp.status_code == 202 and resp.json()["status"] == "REVERSING"
    [evt] = outbox_events("payment.reversal_requested")
    payload = PaymentReversalRequested.model_validate(evt.payload)
    assert str(payload.requested_by) == str(staff) and payload.ledger_reference == f"PAY-{pid}"
    assert payload.reason == "customer dispute" and str(payload.amount) == "50.00"
    last = history(pid)[-1]
    assert (last.from_status, last.to_status, last.actor) == ("COMPLETED", "REVERSING", f"{role.lower()}:{staff}")
    replay = reverse(client, pid, staff, role, key=key)
    assert replay.headers["Idempotent-Replayed"] == "true" and len(outbox_events("payment.reversal_requested")) == 1
    orchestrator.send(pid, "REVERSED", reason_code="REVERSED")
    assert load_payment(pid).status == "REVERSED" and "payment.reversed" in event_types(pid)


def test_reversal_failure_returns_to_completed(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid, _, _ = create(client)
    orchestrator.complete(pid)
    completed_at = load_payment(pid).completed_at
    reverse(client, pid)
    orchestrator.send(pid, "COMPLETED", reason_code="REVERSAL_FAILED", reason="ledger rejected reversal")
    payment = load_payment(pid)
    assert payment.status == "COMPLETED" and payment.completed_at == completed_at
    assert payment.ledger_reference == f"PAY-{pid}" and payment.failure_code is None
    assert event_types(pid).count("payment.completed") == 2


def test_reverse_requires_completed_status(client: TestClient, orchestrator: FakeOrchestrator) -> None:
    pid, _, _ = create(client)
    orchestrator.advance(pid, "VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING")
    resp = reverse(client, pid)
    assert resp.status_code == 409 and resp.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert resp.json()["error"]["details"]["status"] == "PROCESSING"
    assert reverse(client, str(uuid.uuid4())).status_code == 404


@pytest.mark.parametrize("role", ["CUSTOMER", "AUDITOR", "FRAUD_ANALYST"])
def test_reverse_is_staff_only(client: TestClient, orchestrator: FakeOrchestrator, role: str) -> None:
    pid, src, _ = create(client)
    orchestrator.complete(pid)
    resp = reverse(client, pid, src.customer_id if role == "CUSTOMER" else None, role)
    assert resp.status_code == 403
