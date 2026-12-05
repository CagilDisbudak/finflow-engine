"""Scheduled transfer dispatch (FR-PAY-3), run by Celery beat every 15 seconds.

Zamanlanmış transferlerin gönderimi (FR-PAY-3); Celery beat tarafından 15 saniyede bir çalıştırılır.

A scheduled payment stays ``CREATED`` with ``dispatched_at IS NULL`` and no ``payment.requested``.
When due, it is locked with ``FOR UPDATE SKIP LOCKED`` (several beat workers never dispatch the same row),
``dispatched_at`` is set and ``payment.requested`` is written to the outbox in the same transaction.
Vadesi gelen ödeme ``SKIP LOCKED`` ile kilitlenir, ``dispatched_at`` yazılır ve ``payment.requested``
aynı işlemde outbox'a eklenir.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.logging import get_logger
from finflow_common.outbox.sqlalchemy import Messaging
from payment_service.repositories import PaymentRepository
from payment_service.services import events

log = get_logger(__name__)


class ScheduledPaymentDispatcher:
    def __init__(self, session_factory: sessionmaker[Session], messaging: Messaging, *, batch_size: int = 100,
                 max_batches: int = 50) -> None:
        self.session_factory = session_factory
        self.messaging = messaging
        self.batch_size = batch_size
        self.max_batches = max_batches

    def dispatch_due(self) -> int:
        """Dispatch every due scheduled payment (bounded number of batches per run). Returns the count."""
        total = 0
        for _ in range(self.max_batches):
            dispatched = self._dispatch_batch()
            total += dispatched
            if dispatched < self.batch_size:
                break
        if total:
            log.info("scheduled_payments_dispatched", count=total)
        return total

    def _dispatch_batch(self) -> int:
        with self.session_factory() as session, session.begin():
            due = PaymentRepository(session).lock_due_scheduled(self.batch_size)
            now = datetime.now(UTC)
            for payment in due:
                payment.dispatched_at = now
                payment.updated_at = now
                # Reuse the creating request's correlation id → one trace for the whole business flow.
                # Oluşturan isteğin korelasyon kimliği yeniden kullanılır.
                self.messaging.add(session, events.payment_requested(payment, now,
                                                                     correlation_id=payment.correlation_id))
            return len(due)
