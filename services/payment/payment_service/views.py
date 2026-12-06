"""Response representations shared by the application services and the API (docs/api.md §3).

Uygulama servisleri ve API tarafından paylaşılan yanıt gösterimleri (docs/api.md §3).
Amounts are serialised as strings (``"200.00"``), timestamps as ISO-8601 UTC.
Tutarlar metin (``"200.00"``), zamanlar ISO-8601 UTC olarak serileştirilir.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from finflow_common.events.schemas import PaymentStatus, PaymentType
from finflow_common.fx import FxRateValue
from finflow_common.money import MoneyAmount
from payment_service.models import Payment, PaymentStatusHistory


class StatusHistoryView(BaseModel):
    from_status: PaymentStatus | None
    to_status: PaymentStatus
    reason_code: str | None
    reason: str | None
    actor: str
    saga_step: str | None
    created_at: datetime

    @classmethod
    def from_model(cls, row: PaymentStatusHistory) -> StatusHistoryView:
        return cls(from_status=row.from_status, to_status=row.to_status, reason_code=row.reason_code,
                   reason=row.reason, actor=row.actor, saga_step=row.saga_step, created_at=row.created_at)


class PaymentView(BaseModel):
    id: uuid.UUID
    payment_type: PaymentType
    status: PaymentStatus
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None
    destination_account_id: uuid.UUID | None
    amount: MoneyAmount
    currency: str
    description: str | None
    scheduled_for: datetime | None
    original_payment_id: uuid.UUID | None
    refunded_amount: MoneyAmount
    cancellation_requested: bool
    ledger_reference: str | None
    failure_code: str | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    destination_amount: MoneyAmount | None = None
    destination_currency: str | None = None
    fx_rate: FxRateValue | None = None
    fx_mid_rate: FxRateValue | None = None
    fx_quote_id: uuid.UUID | None = None

    @classmethod
    def fields_of(cls, p: Payment) -> dict[str, Any]:
        return {
            "id": p.id, "payment_type": p.payment_type, "status": p.status, "initiator_id": p.initiator_id,
            "source_account_id": p.source_account_id, "destination_account_id": p.destination_account_id,
            "amount": p.amount, "currency": p.currency, "description": p.description,
            "scheduled_for": p.scheduled_for, "original_payment_id": p.original_payment_id,
            "refunded_amount": p.refunded_amount, "cancellation_requested": p.cancellation_requested,
            "ledger_reference": p.ledger_reference, "failure_code": p.failure_code,
            "failure_reason": p.failure_reason, "created_at": p.created_at, "updated_at": p.updated_at,
            "completed_at": p.completed_at, "destination_amount": p.destination_amount,
            "destination_currency": p.destination_currency, "fx_rate": p.fx_rate, "fx_mid_rate": p.fx_mid_rate,
            "fx_quote_id": p.fx_quote_id,
        }

    @classmethod
    def from_model(cls, payment: Payment) -> PaymentView:
        return cls(**cls.fields_of(payment))


class PaymentDetailView(PaymentView):
    status_history: list[StatusHistoryView]

    @classmethod
    def build(cls, payment: Payment, history: Iterable[PaymentStatusHistory]) -> PaymentDetailView:
        return cls(**cls.fields_of(payment), status_history=[StatusHistoryView.from_model(h) for h in history])


def payment_json(payment: Payment) -> dict[str, Any]:
    """JSON-ready payment body (stored verbatim for idempotent replays). / Tekrar için saklanan gövde."""
    return PaymentView.from_model(payment).model_dump(mode="json")
