"""Applies state-machine plans: status change + history row + outbox events in ONE transaction.

Durum makinesi planlarını uygular: durum değişikliği + geçmiş kaydı + outbox olayları TEK işlemde.

Callers must hold a row lock (``SELECT … FOR UPDATE``) on the payment. For a REFUND payment that ends
``FAILED``, ``CANCELLED`` or ``REVERSED`` the original payment is locked as well (lock order: refund row →
original row, never the reverse) and its ``refunded_amount`` is decremented (INV-13 bookkeeping).
Çağıran, ödeme satırını kilitlemiş olmalıdır. Başarısız/iptal/ters çevrilmiş iadelerde asıl ödemenin
``refunded_amount`` değeri azaltılır (kilit sırası: iade satırı → asıl satır).
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import event
from sqlalchemy.orm import Session

from finflow_common.events.schemas import PaymentStatus, PaymentType
from finflow_common.events.schemas import ledger_reference as default_ledger_reference
from finflow_common.logging import get_logger
from finflow_common.metrics import PAYMENTS
from finflow_common.money import ZERO
from finflow_common.outbox.sqlalchemy import Messaging
from payment_service.domain.state_machine import STATUS_CHANGED, TERMINAL_STATUSES, TransitionPlan, plan_transition
from payment_service.models import Payment
from payment_service.repositories import PaymentRepository
from payment_service.services import events

log = get_logger(__name__)

_METRICS_KEY = "payment_terminal_metrics"
#: A refund that ends in one of these statuses gives its amount back to the original payment.
#: Bu durumlardan birinde biten iade, tutarını asıl ödemeye geri verir.
REFUND_RELEASING_STATUSES = frozenset({PaymentStatus.FAILED, PaymentStatus.CANCELLED, PaymentStatus.REVERSED})


def utcnow() -> datetime:
    return datetime.now(UTC)


@event.listens_for(Session, "after_commit")
def _count_after_commit(session: Session) -> None:
    """Count outcomes only once the transaction really committed. / Yalnızca commit sonrası sayılır."""
    for payment_type, status in session.info.pop(_METRICS_KEY, []):
        PAYMENTS.labels(payment_type, status).inc()


@event.listens_for(Session, "after_rollback")
def _discard_after_rollback(session: Session) -> None:
    session.info.pop(_METRICS_KEY, None)


class PaymentLifecycle:
    def __init__(self, messaging: Messaging) -> None:
        self.messaging = messaging

    def record_creation(self, session: Session, payment: Payment, *, actor: str, reason: str | None = None) -> None:
        """First history row (``NULL → CREATED``) and its ``payment.status_changed`` event."""
        PaymentRepository(session).add_history(payment_id=payment.id, from_status=None,
                                               to_status=PaymentStatus.CREATED.value, actor=actor, reason=reason,
                                               created_at=payment.created_at)
        self.messaging.add(session, events.lifecycle(STATUS_CHANGED, payment, from_status=None,
                                                     to_status=PaymentStatus.CREATED.value,
                                                     changed_at=payment.created_at, reason=reason))

    def transition(
        self,
        session: Session,
        payment: Payment,
        to_status: PaymentStatus | str,
        *,
        actor: str,
        reason_code: str | None = None,
        reason: str | None = None,
        saga_step: str | None = None,
        ledger_reference: str | None = None,
        now: datetime | None = None,
    ) -> TransitionPlan:
        """Apply a transition (raises :class:`InvalidTransition`; same status → no-op).

        Geçişi uygular (geçersizse hata; aynı durum → etkisiz).
        """
        plan = plan_transition(payment.payment_type, payment.status, to_status)
        if plan.noop:
            return plan
        at = now or utcnow()
        target = plan.to_status
        payment.status = target.value
        payment.updated_at = at
        if target is PaymentStatus.COMPLETED:
            # First completion stamps completed_at; REVERSING → COMPLETED (reversal failed) keeps it.
            # İlk tamamlanma completed_at'i yazar; başarısız ters kayıt sonrası korunur.
            if payment.completed_at is None:
                payment.completed_at = at
            payment.ledger_reference = (ledger_reference or payment.ledger_reference
                                        or default_ledger_reference(payment.id))
        elif target is PaymentStatus.FAILED:
            payment.failure_code = reason_code or "PAYMENT_FAILED"
            payment.failure_reason = reason

        PaymentRepository(session).add_history(payment_id=payment.id, from_status=plan.from_status.value,
                                               to_status=target.value, actor=actor, reason_code=reason_code,
                                               reason=reason, saga_step=saga_step, created_at=at)
        for event_type in plan.events:
            self.messaging.add(session, events.lifecycle(event_type, payment, from_status=plan.from_status.value,
                                                         to_status=target.value, changed_at=at,
                                                         reason_code=reason_code, reason=reason))
        if payment.payment_type == PaymentType.REFUND.value and target in REFUND_RELEASING_STATUSES:
            self._release_refund(session, payment, at)
        if target in TERMINAL_STATUSES or target is PaymentStatus.COMPLETED:
            session.info.setdefault(_METRICS_KEY, []).append((payment.payment_type, target.value))
        session.flush()
        return plan

    @staticmethod
    def _release_refund(session: Session, refund: Payment, at: datetime) -> None:
        """Give a failed/cancelled/reversed refund's amount back to the original (under its row lock).

        Başarısız/iptal/ters çevrilmiş iadenin tutarını asıl ödemeye geri verir (satır kilidi altında).
        """
        if refund.original_payment_id is None:  # pragma: no cover - forbidden by ck_payments_refund_original
            return
        original = PaymentRepository(session).get(refund.original_payment_id, lock=True)
        if original is None:  # pragma: no cover - forbidden by the foreign key
            return
        remaining = original.refunded_amount - refund.amount
        if remaining < ZERO:
            log.error("refund_bookkeeping_inconsistent", original_payment_id=str(original.id),
                      refund_id=str(refund.id), refunded_amount=str(original.refunded_amount))
            remaining = ZERO
        original.refunded_amount = remaining
        original.updated_at = at
