"""Builders for the events published by the payment service (validated against the shared catalog).

Ödeme servisinin yayımladığı olayların oluşturucuları (ortak katalog şemalarına göre doğrulanır).
Every payment event is keyed by ``payment_id`` → strict per-payment ordering within a topic.
Her ödeme olayı ``payment_id`` ile anahtarlanır → topic içinde ödeme başına sıralama.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from finflow_common.events import EventEnvelope, new_event
from finflow_common.events.schemas import ledger_reference as default_ledger_reference
from payment_service import SERVICE_NAME
from payment_service.models import Payment


def _common(payment: Payment) -> dict[str, object]:
    return {
        "payment_id": payment.id,
        "payment_type": payment.payment_type,
        "initiator_id": payment.initiator_id,
        "source_account_id": payment.source_account_id,
        "destination_account_id": payment.destination_account_id,
        "amount": payment.amount,
        "currency": payment.currency,
        # Cross-currency transfers (None otherwise). / Dövizli transferler (aksi halde None).
        "destination_amount": payment.destination_amount,
        "destination_currency": payment.destination_currency,
    }


def payment_requested(payment: Payment, requested_at: datetime, *, correlation_id: str | None = None) -> EventEnvelope:
    """``payment.requested`` – starts the saga in the orchestrator. / Orkestratörde saga'yı başlatır."""
    payload = {**_common(payment), "description": payment.description,
               "original_payment_id": payment.original_payment_id, "requested_at": requested_at,
               "fx_rate": payment.fx_rate, "fx_mid_rate": payment.fx_mid_rate}
    return new_event("payment.requested", payload, producer=SERVICE_NAME, key=str(payment.id),
                     correlation_id=correlation_id)


def lifecycle(event_type: str, payment: Payment, *, from_status: str | None, to_status: str,
              changed_at: datetime, reason_code: str | None = None, reason: str | None = None) -> EventEnvelope:
    """``payment.status_changed`` or a specific lifecycle event (same payload schema)."""
    payload = {**_common(payment), "from_status": from_status, "to_status": to_status, "reason_code": reason_code,
               "reason": reason, "ledger_reference": payment.ledger_reference, "created_at": payment.created_at,
               "changed_at": changed_at}
    return new_event(event_type, payload, producer=SERVICE_NAME, key=str(payment.id))


def reversal_requested(payment: Payment, *, requested_by: uuid.UUID, reason: str) -> EventEnvelope:
    payload = {**_common(payment), "requested_by": requested_by, "reason": reason,
               "ledger_reference": payment.ledger_reference or default_ledger_reference(payment.id)}
    return new_event("payment.reversal_requested", payload, producer=SERVICE_NAME, key=str(payment.id))


def cancellation_requested(payment: Payment, *, requested_by: uuid.UUID, reason: str | None) -> EventEnvelope:
    payload = {"payment_id": payment.id, "requested_by": requested_by, "reason": reason}
    return new_event("payment.cancellation_requested", payload, producer=SERVICE_NAME, key=str(payment.id))
