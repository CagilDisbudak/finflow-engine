"""Payment lifecycle state machine – the only authority on status changes (ARCHITECTURE §5).

Ödeme yaşam döngüsü durum makinesi – durum değişikliklerinin tek yetkilisi (ARCHITECTURE §5).

Pure domain logic, no I/O. The application layer (``services/lifecycle.py``) applies a
:class:`TransitionPlan` by appending ``payment_status_history`` and writing the planned events to the
outbox in the same database transaction.
Saf alan mantığıdır, G/Ç içermez. Uygulama katmanı planı aynı veritabanı işleminde durum geçmişine ve
outbox'a yazar.

Transition table / Geçiş tablosu::

    CREATED         → VALIDATING | CANCELLED
    VALIDATING      → FRAUD_CHECK | FAILED | CANCELLED
    FRAUD_CHECK     → FUNDS_RESERVED | PROCESSING (DEPOSIT only) | FAILED | CANCELLED
    FUNDS_RESERVED  → PROCESSING | FAILED | CANCELLED
    PROCESSING      → COMPLETED | FAILED
    COMPLETED       → REVERSING
    REVERSING       → REVERSED | COMPLETED (reversal failed / ters kayıt başarısız)
    FAILED, CANCELLED, REVERSED → (terminal / son durum)
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from finflow_common.events.schemas import PaymentStatus, PaymentType

S = PaymentStatus

#: Allowed transitions for every payment type. / Tüm ödeme tipleri için izinli geçişler.
TRANSITIONS: Mapping[PaymentStatus, frozenset[PaymentStatus]] = {
    S.CREATED: frozenset({S.VALIDATING, S.CANCELLED}),
    S.VALIDATING: frozenset({S.FRAUD_CHECK, S.FAILED, S.CANCELLED}),
    S.FRAUD_CHECK: frozenset({S.FUNDS_RESERVED, S.FAILED, S.CANCELLED}),
    S.FUNDS_RESERVED: frozenset({S.PROCESSING, S.FAILED, S.CANCELLED}),
    S.PROCESSING: frozenset({S.COMPLETED, S.FAILED}),
    S.COMPLETED: frozenset({S.REVERSING}),
    S.REVERSING: frozenset({S.REVERSED, S.COMPLETED}),
    S.FAILED: frozenset(),
    S.CANCELLED: frozenset(),
    S.REVERSED: frozenset(),
}

#: Extra transitions that only exist for specific payment types.
#: Deposits skip fund reservation (cash comes from outside): FRAUD_CHECK → PROCESSING.
#: Para yatırma işlemleri rezervasyonu atlar (para dışarıdan gelir).
TYPE_SPECIFIC_TRANSITIONS: Mapping[PaymentType, Mapping[PaymentStatus, frozenset[PaymentStatus]]] = {
    PaymentType.DEPOSIT: {S.FRAUD_CHECK: frozenset({S.PROCESSING})},
}

TERMINAL_STATUSES: frozenset[PaymentStatus] = frozenset({S.FAILED, S.CANCELLED, S.REVERSED})

#: In-flight statuses where cancellation is only *requested* (orchestrator honours it at a step boundary).
#: İptalin yalnızca *talep edildiği* işlemdeki durumlar (orkestratör adım sınırında uygular).
CANCELLATION_REQUEST_STATUSES: frozenset[PaymentStatus] = frozenset({S.VALIDATING, S.FRAUD_CHECK, S.FUNDS_RESERVED})

#: Statuses counted as "pending" (non-terminal, saga work outstanding). / Bekleyen (son olmayan) durumlar.
PENDING_STATUSES: frozenset[PaymentStatus] = frozenset(
    {S.CREATED, S.VALIDATING, S.FRAUD_CHECK, S.FUNDS_RESERVED, S.PROCESSING, S.REVERSING}
)

# Lifecycle event names. / Yaşam döngüsü olay adları.
STATUS_CHANGED = "payment.status_changed"
VALIDATED = "payment.validated"
REJECTED = "payment.rejected"
FAILED_EVENT = "payment.failed"
COMPLETED_EVENT = "payment.completed"
CANCELLED_EVENT = "payment.cancelled"
REVERSED_EVENT = "payment.reversed"


class InvalidTransition(Exception):  # noqa: N818 - domain vocabulary
    """Raised for a transition the table does not allow. / Tablonun izin vermediği geçiş."""

    def __init__(self, payment_type: PaymentType, from_status: PaymentStatus, to_status: PaymentStatus) -> None:
        super().__init__(f"Invalid transition {from_status} → {to_status} for {payment_type} payment")
        self.payment_type = payment_type
        self.from_status = from_status
        self.to_status = to_status


@dataclass(frozen=True)
class TransitionPlan:
    """What applying a transition means. / Bir geçişin uygulanmasının anlamı.

    ``noop`` is true when the payment is already in the target status (idempotent re-application).
    ``events`` lists the outbox events to write, ``payment.status_changed`` first.
    """

    payment_type: PaymentType
    from_status: PaymentStatus
    to_status: PaymentStatus
    noop: bool
    events: tuple[str, ...]

    @property
    def is_terminal(self) -> bool:
        return self.to_status in TERMINAL_STATUSES


def allowed_targets(payment_type: PaymentType | str, from_status: PaymentStatus | str) -> frozenset[PaymentStatus]:
    """All statuses reachable in one step. / Tek adımda ulaşılabilen durumlar."""
    ptype, current = PaymentType(payment_type), PaymentStatus(from_status)
    extra = TYPE_SPECIFIC_TRANSITIONS.get(ptype, {}).get(current, frozenset())
    return TRANSITIONS[current] | extra


def can_transition(payment_type: PaymentType | str, from_status: PaymentStatus | str,
                   to_status: PaymentStatus | str) -> bool:
    return PaymentStatus(to_status) in allowed_targets(payment_type, from_status)


def lifecycle_event_for(from_status: PaymentStatus | str, to_status: PaymentStatus | str) -> str | None:
    """Specific lifecycle event accompanying ``payment.status_changed`` (``None`` if there is none).

    ``payment.status_changed`` olayına eşlik eden özel yaşam döngüsü olayı.
    """
    src, dst = PaymentStatus(from_status), PaymentStatus(to_status)
    if src is S.VALIDATING and dst is S.FRAUD_CHECK:
        return VALIDATED
    if dst is S.FAILED:
        # Rejections happen before money is touched (validation / fraud); later failures are compensated.
        # Reddetme, paraya dokunulmadan önce olur; sonraki hatalar telafi edilir.
        return REJECTED if src in (S.VALIDATING, S.FRAUD_CHECK) else FAILED_EVENT
    if dst is S.COMPLETED:
        return COMPLETED_EVENT
    if dst is S.CANCELLED:
        return CANCELLED_EVENT
    if dst is S.REVERSED:
        return REVERSED_EVENT
    return None


def plan_transition(payment_type: PaymentType | str, from_status: PaymentStatus | str,
                    to_status: PaymentStatus | str) -> TransitionPlan:
    """Validate a transition and describe its effects. / Geçişi doğrular ve etkilerini tanımlar.

    * same status → ``noop=True`` (idempotent) / aynı durum → etkisiz
    * allowed → events to write / izinli → yazılacak olaylar
    * otherwise → :class:`InvalidTransition` / aksi halde hata
    """
    ptype, src, dst = PaymentType(payment_type), PaymentStatus(from_status), PaymentStatus(to_status)
    if src is dst:
        return TransitionPlan(ptype, src, dst, noop=True, events=())
    if dst not in allowed_targets(ptype, src):
        raise InvalidTransition(ptype, src, dst)
    specific = lifecycle_event_for(src, dst)
    events = (STATUS_CHANGED, specific) if specific else (STATUS_CHANGED,)
    return TransitionPlan(ptype, src, dst, noop=False, events=events)


def is_terminal(status: PaymentStatus | str) -> bool:
    return PaymentStatus(status) in TERMINAL_STATUSES
