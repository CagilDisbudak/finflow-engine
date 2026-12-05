"""Read-side queries behind ``/internal/v1/*`` (reconciliation, gateway outbox overview).

``/internal/v1/*`` uç noktalarının okuma sorguları (mutabakat, gateway outbox görünümü).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.money import format_amount
from finflow_common.outbox.sqlalchemy import Messaging
from payment_service.repositories import PaymentRepository


class InternalQueries:
    def __init__(self, session_factory: sessionmaker[Session], messaging: Messaging) -> None:
        self.session_factory = session_factory
        self.messaging = messaging

    def pending(self, older_than_seconds: int, limit: int) -> list[dict[str, Any]]:
        now = datetime.now(UTC)
        with self.session_factory() as session:
            rows = PaymentRepository(session).pending(older_than_seconds, limit)
            return [
                {
                    "payment_id": str(p.id), "payment_type": p.payment_type, "status": p.status,
                    "amount": format_amount(p.amount), "currency": p.currency,
                    "source_account_id": str(p.source_account_id) if p.source_account_id else None,
                    "destination_account_id": str(p.destination_account_id) if p.destination_account_id else None,
                    "cancellation_requested": p.cancellation_requested,
                    "created_at": p.created_at.isoformat(), "updated_at": p.updated_at.isoformat(),
                    "dispatched_at": p.dispatched_at.isoformat() if p.dispatched_at else None,
                    "age_seconds": round((now - (p.dispatched_at or p.created_at)).total_seconds(), 3),
                }
                for p in rows
            ]

    def completed(self, since: datetime | None, limit: int) -> list[dict[str, Any]]:
        with self.session_factory() as session:
            rows = PaymentRepository(session).completed_since(since, limit)
            return [
                {
                    "payment_id": str(p.id), "payment_type": p.payment_type, "status": p.status,
                    "ledger_reference": p.ledger_reference, "amount": format_amount(p.amount),
                    "currency": p.currency, "completed_at": p.completed_at.isoformat() if p.completed_at else None,
                }
                for p in rows
            ]

    def outbox_stats(self) -> dict[str, Any]:
        with self.session_factory() as session:
            return self.messaging.stats(session)
