"""Topic and event-type catalog: the single registry of message contracts.

Topic ve olay tipi kataloğu: mesaj sözleşmelerinin tek kaydı.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel

from finflow_common.events import schemas as s


@dataclass(frozen=True)
class TopicSpec:
    name: str
    partitions: int
    description: str
    description_tr: str
    key: str


@dataclass(frozen=True)
class EventSpec:
    event_type: str
    topic: str
    version: int
    model: type[BaseModel]
    producer: str
    kind: str  # "event" | "command"
    description: str
    description_tr: str


# Command topics / Komut topic'leri
ACCOUNT_COMMANDS = "account.commands"
LEDGER_COMMANDS = "ledger.commands"
FRAUD_COMMANDS = "fraud.commands"
PAYMENT_COMMANDS = "payment.commands"

_EVENTS: list[EventSpec] = [
    # identity / account
    EventSpec(
        "customer.registered",
        "customer.registered",
        1,
        s.CustomerRegistered,
        "identity-service",
        "event",
        "A customer registered.",
        "Bir müşteri kayıt oldu.",
    ),
    EventSpec(
        "account.created",
        "account.created",
        1,
        s.AccountCreated,
        "account-service",
        "event",
        "A bank account or wallet was opened.",
        "Bir banka hesabı veya cüzdan açıldı.",
    ),
    EventSpec(
        "account.status_changed",
        "account.status_changed",
        1,
        s.AccountStatusChanged,
        "account-service",
        "event",
        "Account frozen, unfrozen or closed.",
        "Hesap donduruldu, çözüldü veya kapatıldı.",
    ),
    # payment
    EventSpec(
        "payment.requested",
        "payment.requested",
        1,
        s.PaymentRequested,
        "payment-service",
        "event",
        "A payment was accepted and must be processed.",
        "Bir ödeme kabul edildi ve işlenmeli.",
    ),
    EventSpec(
        "payment.reversal_requested",
        "payment.reversal_requested",
        1,
        s.PaymentReversalRequested,
        "payment-service",
        "event",
        "Reversal of a completed payment requested.",
        "Tamamlanmış bir ödemenin ters kaydı istendi.",
    ),
    EventSpec(
        "payment.cancellation_requested",
        "payment.cancellation_requested",
        1,
        s.PaymentCancellationRequested,
        "payment-service",
        "event",
        "Cancellation of an in-flight payment requested.",
        "İşlemdeki bir ödemenin iptali istendi.",
    ),
    EventSpec(
        "payment.status_changed",
        "payment.status_changed",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Any payment status transition.",
        "Herhangi bir ödeme durum geçişi.",
    ),
    EventSpec(
        "payment.validated",
        "payment.validated",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Accounts validated (VALIDATING → FRAUD_CHECK).",
        "Hesaplar doğrulandı.",
    ),
    EventSpec(
        "payment.rejected",
        "payment.rejected",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Payment rejected by validation or fraud.",
        "Ödeme doğrulama veya dolandırıcılık kontrolünce reddedildi.",
    ),
    EventSpec(
        "payment.completed",
        "payment.completed",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Payment completed.",
        "Ödeme tamamlandı.",
    ),
    EventSpec(
        "payment.failed",
        "payment.failed",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Payment failed (after compensation).",
        "Ödeme başarısız oldu (telafi sonrası).",
    ),
    EventSpec(
        "payment.cancelled",
        "payment.cancelled",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Payment cancelled.",
        "Ödeme iptal edildi.",
    ),
    EventSpec(
        "payment.reversed",
        "payment.reversed",
        1,
        s.PaymentLifecycleEvent,
        "payment-service",
        "event",
        "Payment reversed with compensating entries.",
        "Ödeme telafi kayıtlarıyla ters çevrildi.",
    ),
    # commands
    EventSpec(
        "account.validate_payment",
        ACCOUNT_COMMANDS,
        1,
        s.ValidatePaymentCommand,
        "orchestrator-service",
        "command",
        "Validate source/destination accounts.",
        "Kaynak/hedef hesapları doğrula.",
    ),
    EventSpec(
        "account.reserve_funds",
        ACCOUNT_COMMANDS,
        1,
        s.ReserveFundsCommand,
        "orchestrator-service",
        "command",
        "Reserve funds on an account.",
        "Hesapta fon rezerve et.",
    ),
    EventSpec(
        "account.release_funds",
        ACCOUNT_COMMANDS,
        1,
        s.ReleaseFundsCommand,
        "orchestrator-service",
        "command",
        "Release a reservation.",
        "Rezervasyonu serbest bırak.",
    ),
    EventSpec(
        "account.capture_funds",
        ACCOUNT_COMMANDS,
        1,
        s.CaptureFundsCommand,
        "orchestrator-service",
        "command",
        "Capture a reservation (and credit destination).",
        "Rezervasyonu tahsil et (ve hedefe aktar).",
    ),
    EventSpec(
        "account.credit_funds",
        ACCOUNT_COMMANDS,
        1,
        s.CreditFundsCommand,
        "orchestrator-service",
        "command",
        "Credit an account (deposit / reversal).",
        "Hesaba alacak kaydet.",
    ),
    EventSpec(
        "ledger.post_entry",
        LEDGER_COMMANDS,
        1,
        s.PostLedgerEntryCommand,
        "orchestrator-service",
        "command",
        "Post a balanced journal entry.",
        "Dengeli yevmiye kaydı oluştur.",
    ),
    EventSpec(
        "ledger.post_reversal",
        LEDGER_COMMANDS,
        1,
        s.PostLedgerReversalCommand,
        "orchestrator-service",
        "command",
        "Post a compensating reversal entry.",
        "Telafi edici ters kayıt oluştur.",
    ),
    EventSpec(
        "fraud.evaluate_payment",
        FRAUD_COMMANDS,
        1,
        s.EvaluatePaymentCommand,
        "orchestrator-service",
        "command",
        "Evaluate fraud risk.",
        "Dolandırıcılık riskini değerlendir.",
    ),
    EventSpec(
        "payment.transition_status",
        PAYMENT_COMMANDS,
        1,
        s.TransitionPaymentStatusCommand,
        "orchestrator-service",
        "command",
        "Move a payment to a new status.",
        "Ödemeyi yeni duruma taşı.",
    ),
    EventSpec(
        "notification.requested",
        "notification.requested",
        1,
        s.NotificationRequested,
        "orchestrator-service",
        "command",
        "Send a customer notification.",
        "Müşteri bildirimi gönder.",
    ),
    # replies
    EventSpec(
        "account.validated",
        "account.validated",
        1,
        s.AccountsValidated,
        "account-service",
        "event",
        "Accounts are valid for the payment.",
        "Hesaplar ödeme için geçerli.",
    ),
    EventSpec(
        "account.validation_failed",
        "account.validation_failed",
        1,
        s.AccountValidationFailed,
        "account-service",
        "event",
        "Account validation failed.",
        "Hesap doğrulaması başarısız.",
    ),
    EventSpec(
        "funds.reserved",
        "funds.reserved",
        1,
        s.FundsReserved,
        "account-service",
        "event",
        "Funds reserved.",
        "Fon rezerve edildi.",
    ),
    EventSpec(
        "funds.reservation_failed",
        "funds.reservation_failed",
        1,
        s.FundsReservationFailed,
        "account-service",
        "event",
        "Reservation failed.",
        "Rezervasyon başarısız.",
    ),
    EventSpec(
        "funds.released",
        "funds.released",
        1,
        s.FundsReleased,
        "account-service",
        "event",
        "Reservation released.",
        "Rezervasyon serbest bırakıldı.",
    ),
    EventSpec(
        "funds.captured",
        "funds.captured",
        1,
        s.FundsCaptured,
        "account-service",
        "event",
        "Reservation captured.",
        "Rezervasyon tahsil edildi.",
    ),
    EventSpec(
        "funds.capture_failed",
        "funds.capture_failed",
        1,
        s.FundsCaptureFailed,
        "account-service",
        "event",
        "Capture failed.",
        "Tahsil başarısız.",
    ),
    EventSpec(
        "funds.credited",
        "funds.credited",
        1,
        s.FundsCredited,
        "account-service",
        "event",
        "Account credited.",
        "Hesaba alacak kaydedildi.",
    ),
    EventSpec(
        "funds.credit_failed",
        "funds.credit_failed",
        1,
        s.FundsCreditFailed,
        "account-service",
        "event",
        "Credit failed.",
        "Alacak kaydı başarısız.",
    ),
    EventSpec(
        "ledger.posted",
        "ledger.posted",
        1,
        s.LedgerPosted,
        "ledger-service",
        "event",
        "Balanced entry posted.",
        "Dengeli kayıt deftere işlendi.",
    ),
    EventSpec(
        "ledger.posting_failed",
        "ledger.posting_failed",
        1,
        s.LedgerPostingFailed,
        "ledger-service",
        "event",
        "Posting rejected.",
        "Kayıt reddedildi.",
    ),
    EventSpec(
        "fraud.checked",
        "fraud.checked",
        1,
        s.FraudChecked,
        "fraud-service",
        "event",
        "Fraud assessment result.",
        "Dolandırıcılık değerlendirme sonucu.",
    ),
    EventSpec(
        "fraud.reviewed",
        "fraud.reviewed",
        1,
        s.FraudReviewed,
        "fraud-service",
        "event",
        "Analyst review decision.",
        "Analist inceleme kararı.",
    ),
    EventSpec(
        "saga.state_changed",
        "saga.state_changed",
        1,
        s.SagaStateChanged,
        "orchestrator-service",
        "event",
        "Saga step progressed.",
        "Saga adımı ilerledi.",
    ),
    EventSpec(
        "notification.sent",
        "notification.sent",
        1,
        s.NotificationSent,
        "notification-service",
        "event",
        "Notification delivered.",
        "Bildirim gönderildi.",
    ),
    EventSpec(
        "audit.recorded",
        "audit.recorded",
        1,
        s.AuditRecorded,
        "*",
        "event",
        "Audit trail record.",
        "Denetim izi kaydı.",
    ),
    EventSpec(
        "reconciliation.completed",
        "reconciliation.completed",
        1,
        s.ReconciliationCompleted,
        "reporting-service",
        "event",
        "Reconciliation run finished.",
        "Mutabakat çalışması tamamlandı.",
    ),
]

EVENT_TYPES: dict[str, EventSpec] = {e.event_type: e for e in _EVENTS}

_KEYS = {
    "customer.registered": "customer_id",
    "account.created": "account_id",
    "account.status_changed": "account_id",
    "notification.requested": "customer_id",
    "notification.sent": "customer_id",
    "audit.recorded": "resource_id",
    "reconciliation.completed": "report_id",
}


def _topics() -> dict[str, TopicSpec]:
    topics: dict[str, TopicSpec] = {}
    for spec in _EVENTS:
        if spec.topic in topics:
            continue
        topics[spec.topic] = TopicSpec(
            name=spec.topic,
            partitions=6,
            description=spec.description if spec.kind == "event" else f"Commands for {spec.topic.split('.')[0]}",
            description_tr=spec.description_tr if spec.kind == "event" else f"{spec.topic.split('.')[0]} komutları",
            key=_KEYS.get(spec.topic, "payment_id"),
        )
    return topics


TOPICS: dict[str, TopicSpec] = _topics()

#: Consumer group per service. / Servis başına tüketici grubu.
CONSUMER_GROUPS: dict[str, str] = {
    name: f"{name}-service"
    for name in ("identity", "account", "payment", "orchestrator", "ledger", "fraud", "notification", "reporting")
}


def retry_topic(group: str) -> str:
    return f"retry.{group}"


def dlq_topic(group: str) -> str:
    return f"dlq.{group}"


def all_topic_names(include_retry: bool = True) -> list[str]:
    names = sorted(TOPICS)
    if include_retry:
        for group in CONSUMER_GROUPS.values():
            names += [retry_topic(group), dlq_topic(group)]
    return names


def topic_for(event_type: str) -> str:
    try:
        return EVENT_TYPES[event_type].topic
    except KeyError as exc:  # pragma: no cover - programming error
        raise KeyError(f"Unknown event type {event_type!r}; add it to the catalog") from exc


def validate_envelope_payload(event_type: str, payload: dict) -> BaseModel:
    """Parse a payload with its registered model (tolerant reader)."""
    return EVENT_TYPES[event_type].model.model_validate(payload)
