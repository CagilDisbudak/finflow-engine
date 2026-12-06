"""Realistic envelope builders (``finflow_common.events.new_event``) + delivery helpers.

Gerçekçi olay zarfı üreticileri ve teslim yardımcıları.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from finflow_common.events import new_event, topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.messaging.consumer import MessageContext

from events.consumers import handle_event

T0 = datetime(2026, 12, 5, 12, 0, 0, tzinfo=UTC)
_offsets: dict[str, int] = {}


def at(seconds: float = 0, base: datetime = T0) -> datetime:
    return base + timedelta(seconds=seconds)


def _env(event_type: str, payload: dict[str, Any], *, key: str, producer: str,
         occurred_at: datetime | None = None, correlation_id: str | None = None) -> EventEnvelope:
    env = new_event(event_type, payload, producer=producer, key=key,
                    correlation_id=correlation_id or f"corr-{uuid.uuid4().hex[:12]}")
    if occurred_at is not None:
        env = env.model_copy(update={"occurred_at": occurred_at})
    return env


def deliver(env: EventEnvelope, *, topic: str | None = None, partition: int = 0) -> None:
    """Hand an envelope to the reporting handler like the Kafka runtime would."""
    name = topic or topic_for(env.event_type)
    _offsets[name] = _offsets.get(name, 0) + 1
    handle_event(env, MessageContext(topic=name, original_topic=name, partition=partition, offset=_offsets[name]))


# --------------------------------------------------------------------------------------------------
# account-service
# --------------------------------------------------------------------------------------------------
def account_created(account_id: uuid.UUID, customer_id: uuid.UUID, *, currency: str = "USD",
                    account_type: str = "CHECKING", created_at: datetime = T0, status: str = "ACTIVE") -> EventEnvelope:
    return _env("account.created", {
        "account_id": account_id, "customer_id": customer_id, "account_number": "FF12 3456 7890 1234 56",
        "account_type": account_type, "currency": currency, "overdraft_limit": "0.00", "status": status,
        "created_at": created_at,
    }, key=str(account_id), producer="account-service", occurred_at=created_at)


def account_status_changed(account_id: uuid.UUID, customer_id: uuid.UUID, frm: str, to: str, *,
                           changed_at: datetime) -> EventEnvelope:
    return _env("account.status_changed", {
        "account_id": account_id, "customer_id": customer_id, "from_status": frm, "to_status": to,
        "reason": "test", "changed_at": changed_at,
    }, key=str(account_id), producer="account-service", occurred_at=changed_at)


# --------------------------------------------------------------------------------------------------
# payment-service
# --------------------------------------------------------------------------------------------------
def payment_requested(payment_id: uuid.UUID, *, initiator: uuid.UUID, src: uuid.UUID | None,
                      dst: uuid.UUID | None, amount: str = "100.00", currency: str = "USD",
                      payment_type: str = "TRANSFER", requested_at: datetime = T0,
                      description: str | None = "Rent") -> EventEnvelope:
    return _env("payment.requested", {
        "payment_id": payment_id, "payment_type": payment_type, "initiator_id": initiator,
        "source_account_id": src, "destination_account_id": dst, "amount": amount, "currency": currency,
        "description": description, "requested_at": requested_at,
    }, key=str(payment_id), producer="payment-service", occurred_at=requested_at)


def payment_status(payment_id: uuid.UUID, frm: str | None, to: str, *, initiator: uuid.UUID,
                   src: uuid.UUID | None, dst: uuid.UUID | None, changed_at: datetime, amount: str = "100.00",
                   currency: str = "USD", payment_type: str = "TRANSFER", created_at: datetime | None = T0,
                   reason_code: str | None = None, reason: str | None = None,
                   ledger_reference: str | None = None) -> EventEnvelope:
    return _env("payment.status_changed", {
        "payment_id": payment_id, "payment_type": payment_type, "from_status": frm, "to_status": to,
        "initiator_id": initiator, "source_account_id": src, "destination_account_id": dst, "amount": amount,
        "currency": currency, "reason_code": reason_code, "reason": reason, "ledger_reference": ledger_reference,
        "created_at": created_at, "changed_at": changed_at,
    }, key=str(payment_id), producer="payment-service", occurred_at=changed_at)


HAPPY_PATH = ["CREATED", "VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED"]


def payment_lifecycle(payment_id: uuid.UUID, *, initiator: uuid.UUID, src: uuid.UUID | None,
                      dst: uuid.UUID | None, amount: str = "100.00", currency: str = "USD",
                      payment_type: str = "TRANSFER", start: datetime = T0, step_seconds: float = 0.2,
                      final: str = "COMPLETED", reason_code: str | None = None) -> list[EventEnvelope]:
    """payment.requested + status_changed events up to ``final``. / Bir ödemenin tüm olayları."""
    if final in ("FAILED", "CANCELLED"):
        path = ["CREATED", "VALIDATING", final]
    else:
        path = HAPPY_PATH[: HAPPY_PATH.index(final) + 1]
    events = [payment_requested(payment_id, initiator=initiator, src=src, dst=dst, amount=amount, currency=currency,
                                payment_type=payment_type, requested_at=start)]
    prev = None
    for i, status in enumerate(path):
        events.append(payment_status(
            payment_id, prev, status, initiator=initiator, src=src, dst=dst, amount=amount, currency=currency,
            payment_type=payment_type, created_at=start, changed_at=start + timedelta(seconds=i * step_seconds),
            reason_code=reason_code if status in ("FAILED", "CANCELLED") else None,
            reason="Insufficient available balance" if status == "FAILED" else None,
            ledger_reference=f"PAY-{payment_id}" if status == "COMPLETED" else None,
        ))
        prev = status
    return events


# --------------------------------------------------------------------------------------------------
# ledger / fraud / orchestrator
# --------------------------------------------------------------------------------------------------
def ledger_posted(payment_id: uuid.UUID | None, lines: list[dict[str, Any]], *, reference: str | None = None,
                  entry_type: str = "TRANSFER", currency: str = "USD", posted_at: datetime = T0,
                  entry_id: uuid.UUID | None = None) -> EventEnvelope:
    """``lines``: dicts with account_ref, direction, amount, optional balance_after / customer_id."""
    payload_lines = [{
        "account_ref": str(line["account_ref"]),
        "ledger_account_id": line.get("ledger_account_id", uuid.uuid4()),
        "customer_id": line.get("customer_id"),
        "direction": line["direction"],
        "amount": line["amount"],
        "balance_after": line.get("balance_after"),
        "currency": line.get("currency"),
    } for line in lines]
    return _env("ledger.posted", {
        "saga_id": uuid.uuid4(), "payment_id": payment_id, "step": "POST_LEDGER", "entry_id": entry_id or uuid.uuid4(),
        "reference": reference or f"PAY-{payment_id}", "entry_type": entry_type, "currency": currency,
        "posted_at": posted_at, "lines": payload_lines,
    }, key=str(payment_id), producer="ledger-service", occurred_at=posted_at)


def fraud_checked(payment_id: uuid.UUID, *, risk_level: str = "LOW", decision: str = "APPROVE", score: int = 10,
                  alert_id: uuid.UUID | None = None, occurred_at: datetime = T0,
                  rules: list[str] | None = None) -> EventEnvelope:
    return _env("fraud.checked", {
        "saga_id": uuid.uuid4(), "payment_id": payment_id, "step": "FRAUD_CHECK", "assessment_id": uuid.uuid4(),
        "risk_score": score, "risk_level": risk_level, "decision": decision, "anomaly_score": 0.61,
        "model_version": "iforest-v1", "alert_id": alert_id,
        "rule_hits": [{"rule": r, "score": 30, "description": f"{r} hit", "description_tr": f"{r} tetiklendi"}
                      for r in (rules or [])],
    }, key=str(payment_id), producer="fraud-service", occurred_at=occurred_at)


def fraud_reviewed(payment_id: uuid.UUID, alert_id: uuid.UUID, *, decision: str = "APPROVE",
                   reviewed_at: datetime = T0, reviewer: uuid.UUID | None = None) -> EventEnvelope:
    return _env("fraud.reviewed", {
        "payment_id": payment_id, "alert_id": alert_id, "decision": decision, "reviewer_id": reviewer or uuid.uuid4(),
        "notes": "checked with customer", "reviewed_at": reviewed_at,
    }, key=str(payment_id), producer="fraud-service", occurred_at=reviewed_at)


def saga_state(saga_id: uuid.UUID, payment_id: uuid.UUID, status: str, *, step: str = "VALIDATE_ACCOUNTS",
               occurred_at: datetime = T0, attempts: int = 0, saga_type: str = "TRANSFER") -> EventEnvelope:
    return _env("saga.state_changed", {
        "saga_id": saga_id, "payment_id": payment_id, "saga_type": saga_type, "status": status, "step": step,
        "step_status": "SUCCEEDED", "service": "account-service", "attempts": attempts, "details": {},
        "occurred_at": occurred_at,
    }, key=str(payment_id), producer="orchestrator-service", occurred_at=occurred_at)


def money(value: str) -> Decimal:
    return Decimal(value)
