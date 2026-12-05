"""Builders for pure-domain tests: requests, replies matching the awaited command, walkers.

Saf alan testleri için oluşturucular: istekler, beklenen komuta uyan yanıtlar, yürütücüler.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from finflow_common.events.schemas import (
    PaymentRequested,
    PaymentReversalRequested,
    PaymentType,
    ledger_reference,
)

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import Decision, IncomingEvent, SagaState

NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
NS = uuid.UUID("0b8f0a52-5cbf-4b84-8d0b-6f9d3b8f0001")


class Parties:
    """Stable ids for one test payment. / Bir test ödemesi için sabit kimlikler."""

    def __init__(self) -> None:
        self.payment_id = uuid.uuid4()
        self.initiator = uuid.uuid4()
        self.payee = uuid.uuid4()
        self.source = uuid.uuid4()
        self.destination = uuid.uuid4()


def payment_request(payment_type: PaymentType | str, parties: Parties | None = None, *, amount: str = "200.00",
                    currency: str = "USD", **overrides: Any) -> PaymentRequested:
    p = parties or Parties()
    payment_type = PaymentType(payment_type)
    src = p.source if payment_type != PaymentType.DEPOSIT else None
    dst = p.destination if payment_type != PaymentType.WITHDRAWAL else None
    data: dict[str, Any] = {"payment_id": p.payment_id, "payment_type": payment_type, "initiator_id": p.initiator,
                            "source_account_id": src, "destination_account_id": dst, "amount": amount,
                            "currency": currency, "description": None, "requested_at": NOW}
    data.update(overrides)
    return PaymentRequested.model_validate(data)


def reversal_request(payment_type: PaymentType | str, parties: Parties | None = None, *, amount: str = "200.00",
                     **overrides: Any) -> PaymentReversalRequested:
    p = parties or Parties()
    payment_type = PaymentType(payment_type)
    data: dict[str, Any] = {
        "payment_id": p.payment_id, "payment_type": payment_type, "requested_by": uuid.uuid4(),
        "reason": "chargeback", "initiator_id": p.initiator,
        "source_account_id": p.source if payment_type != PaymentType.DEPOSIT else None,
        "destination_account_id": p.destination if payment_type != PaymentType.WITHDRAWAL else None,
        "amount": amount, "currency": "USD", "ledger_reference": ledger_reference(p.payment_id)}
    data.update(overrides)
    return PaymentReversalRequested.model_validate(data)


def start(payment_type: PaymentType | str, parties: Parties | None = None, **kw: Any) -> Decision:
    return engine.start_payment_saga(payment_request(payment_type, parties, **kw), saga_id=uuid.uuid4(), now=NOW,
                                     event_id=uuid.uuid4())


def start_reversal(payment_type: PaymentType | str, parties: Parties | None = None, *, dst_owner: Any = None,
                   **kw: Any) -> Decision:
    return engine.start_reversal_saga(reversal_request(payment_type, parties, **kw), saga_id=uuid.uuid4(), now=NOW,
                                      event_id=uuid.uuid4(), destination_customer_id=dst_owner)


def event(event_type: str, payload: dict[str, Any]) -> IncomingEvent:
    from orchestrator_service.domain.model import jsonable

    return IncomingEvent(event_type=event_type, payload=jsonable(payload), event_id=uuid.uuid4(), occurred_at=NOW)


def _cmd(state: SagaState) -> dict[str, Any]:
    assert state.last_command is not None, "saga has no awaited command"
    return dict(state.last_command.payload)


def reply_payload(state: SagaState, event_type: str, *, owners: Parties | None = None, **overrides: Any
                  ) -> dict[str, Any]:
    """A valid reply to the saga's awaited command. / Saganın beklediği komuta geçerli yanıt."""
    cmd = _cmd(state)
    c = state.context
    base = {"saga_id": cmd["saga_id"], "payment_id": cmd["payment_id"], "step": cmd["step"]}
    amount, currency = str(c.amount), c.currency
    if event_type == "account.validated":
        def snap(account: Any, owner: Any) -> dict[str, Any] | None:
            if account is None:
                return None
            return {"account_id": account, "customer_id": owner, "currency": currency, "status": "ACTIVE",
                    "account_type": "CHECKING"}
        payee = owners.payee if owners else uuid.uuid4()
        data = {**base, "source": snap(c.source_account_id, c.initiator_id),
                "destination": snap(c.destination_account_id, payee)}
    elif event_type in ("account.validation_failed",):
        data = {**base, "reason_code": "ACCOUNT_NOT_ACTIVE", "reason": "Destination account is frozen"}
    elif event_type == "fraud.checked":
        data = {**base, "assessment_id": uuid.uuid4(), "risk_score": 10, "risk_level": "LOW", "decision": "APPROVE"}
    elif event_type == "funds.reserved":
        data = {**base, "operation_id": cmd["operation_id"], "reservation_id": uuid.uuid4(),
                "account_id": cmd["account_id"], "amount": amount, "currency": currency,
                "available_balance_after": "300.00"}
    elif event_type == "funds.reservation_failed":
        data = {**base, "operation_id": cmd["operation_id"], "account_id": cmd["account_id"],
                "reason_code": "INSUFFICIENT_FUNDS", "reason": "Insufficient available balance"}
    elif event_type == "ledger.posted":
        data = {**base, "entry_id": uuid.uuid4(), "reference": cmd["reference"],
                "entry_type": cmd.get("entry_type", "REVERSAL"), "currency": currency, "posted_at": NOW,
                "lines": []}
    elif event_type == "ledger.posting_failed":
        data = {**base, "reference": cmd["reference"], "reason_code": "LEDGER_REJECTED", "reason": "Posting rejected"}
    elif event_type == "funds.captured":
        data = {**base, "operation_id": cmd["operation_id"], "source_account_id": uuid.uuid4(),
                "destination_account_id": cmd.get("destination_account_id"), "amount": amount, "currency": currency}
    elif event_type == "funds.capture_failed":
        data = {**base, "operation_id": cmd["operation_id"], "reason_code": "CAPTURE_FAILED",
                "reason": "Capture failed"}
    elif event_type == "funds.credited":
        data = {**base, "operation_id": cmd["operation_id"], "account_id": cmd["account_id"], "amount": amount,
                "currency": currency}
    elif event_type == "funds.credit_failed":
        data = {**base, "operation_id": cmd["operation_id"], "account_id": cmd["account_id"],
                "reason_code": "CREDIT_FAILED", "reason": "Credit failed"}
    elif event_type == "funds.released":
        data = {**base, "operation_id": cmd["operation_id"], "released": True}
    else:  # pragma: no cover - programming error in a test
        raise KeyError(event_type)
    data.update(overrides)
    return data


def reply(state: SagaState, event_type: str, **overrides: Any) -> IncomingEvent:
    return event(event_type, reply_payload(state, event_type, **overrides))


def fire(state: SagaState, event_type: str, **overrides: Any) -> Decision:
    """Deliver a reply to the awaited command through ``engine.advance``. / Yanıtı motora ver."""
    return engine.advance(state, reply(state, event_type, **overrides), now=NOW)


def review(state: SagaState, decision: str, *, saga_id: Any = "same") -> Decision:
    payload = {"payment_id": state.payment_id, "alert_id": uuid.uuid4(),
               "saga_id": state.saga_id if saga_id == "same" else saga_id, "decision": decision,
               "reviewer_id": uuid.uuid4(), "reviewed_at": NOW}
    return engine.advance(state, event("fraud.reviewed", payload), now=NOW)


def cancel(state: SagaState, reason: str = "changed my mind") -> Decision:
    payload = {"payment_id": state.payment_id, "requested_by": state.context.initiator_id, "reason": reason}
    return engine.advance(state, event("payment.cancellation_requested", payload), now=NOW)


def transitions(*decisions: Decision) -> list[str]:
    return [p["to_status"] for d in decisions for p in d.emitted("payment.transition_status")]


def tracked_type(decision: Decision) -> str | None:
    cmd = decision.tracked_command
    return cmd.event_type if cmd else None


def money(value: str) -> Decimal:
    return Decimal(value)
