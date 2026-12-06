"""Saga domain model – immutable value objects, no I/O.

Saga alan modeli – değişmez değer nesneleri, G/Ç yok.

The orchestrator's decisions are computed by pure functions over these types (see ``engine.py``). The
application layer persists the resulting state and writes the emitted messages to the outbox in **one**
database transaction.
Orkestratör kararları bu tipler üzerinde saf fonksiyonlarla hesaplanır (bkz. ``engine.py``). Uygulama
katmanı sonucu **tek** bir veritabanı işleminde kalıcılaştırır ve mesajları outbox'a yazar.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Any

from finflow_common.events.schemas import PaymentType, SagaStatus, SagaStep, SagaType
from finflow_common.fx import FxRateValue
from finflow_common.money import CurrencyCode, PositiveAmount, format_amount
from pydantic import BaseModel, ConfigDict

PRODUCER = "orchestrator-service"
ACCOUNT_SERVICE = "account-service"
LEDGER_SERVICE = "ledger-service"
FRAUD_SERVICE = "fraud-service"
PAYMENT_SERVICE = "payment-service"

#: Pseudo step name used in the step log for cancellation requests. / İptal istekleri için sözde adım adı.
CANCEL_STEP = "CANCEL"


class StepStatus(StrEnum):
    """Status of a step-log row. / Adım kaydı durumu.

    ``IGNORED`` (stale/duplicate reply, ARCHITECTURE §6.2), ``REJECTED`` (cancellation refused),
    ``CANCELLED`` (open step closed by a cancellation) and ``STUCK`` extend the §9 list.
    """

    STARTED = "STARTED"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    COMPENSATED = "COMPENSATED"
    RETRIED = "RETRIED"
    IGNORED = "IGNORED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    STUCK = "STUCK"


#: Statuses that close the open row of the same step. / Aynı adımın açık satırını kapatan durumlar.
CLOSING_STEP_STATUSES = frozenset({StepStatus.SUCCEEDED, StepStatus.FAILED, StepStatus.COMPENSATED,
                                   StepStatus.CANCELLED})

TERMINAL_STATUSES = frozenset({SagaStatus.COMPLETED, SagaStatus.FAILED, SagaStatus.CANCELLED})
#: Statuses with an outstanding command guarded by a timeout. / Zaman aşımıyla korunan bekleyen komutlu durumlar.
TIMED_STATUSES = frozenset({SagaStatus.RUNNING, SagaStatus.COMPENSATING})
ACTIVE_STATUSES = frozenset({SagaStatus.RUNNING, SagaStatus.AWAITING_REVIEW, SagaStatus.COMPENSATING,
                             SagaStatus.STUCK})

#: Payment type → saga type (ARCHITECTURE §6.1). / Ödeme tipi → saga tipi.
SAGA_TYPE_BY_PAYMENT_TYPE: dict[PaymentType, SagaType] = {
    PaymentType.TRANSFER: SagaType.TRANSFER,
    PaymentType.WALLET_TRANSFER: SagaType.TRANSFER,
    PaymentType.REFUND: SagaType.TRANSFER,
    PaymentType.WITHDRAWAL: SagaType.WITHDRAWAL,
    PaymentType.DEPOSIT: SagaType.DEPOSIT,
}


def saga_type_for(payment_type: PaymentType | str) -> SagaType:
    return SAGA_TYPE_BY_PAYMENT_TYPE[PaymentType(payment_type)]


class InvalidSagaOperation(Exception):  # noqa: N818 - domain vocabulary
    """Raised when an operator action is not allowed in the saga's status. / Saga durumunda izin verilmeyen işlem."""


class SagaContext(BaseModel):
    """Everything the saga knows about its payment and the money already moved.

    Saganın ödeme ve hâlihazırda hareket etmiş para hakkında bildiği her şey.

    The money flags (``reserved``, ``posted``, ``settled``, ``released``, ``compensation_posted``) drive the
    compensation plan: whatever was done must be undone before the saga may end unsuccessfully.
    Para bayrakları telafi planını belirler: yapılan her şey, saga başarısız bitmeden önce geri alınmalıdır.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")

    # payment facts / ödeme bilgileri
    payment_type: PaymentType
    initiator_id: uuid.UUID
    amount: PositiveAmount
    currency: CurrencyCode
    requested_at: datetime | None = None
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    description: str | None = None
    original_payment_id: uuid.UUID | None = None
    # cross-currency transfer facts (all set or none) / dövizli transfer bilgileri (hepsi ya da hiçbiri)
    destination_amount: PositiveAmount | None = None
    destination_currency: CurrencyCode | None = None
    fx_rate: FxRateValue | None = None
    fx_mid_rate: FxRateValue | None = None
    # reversal facts / ters kayıt bilgileri
    original_ledger_reference: str | None = None
    reversal_reason: str | None = None
    requested_by: uuid.UUID | None = None
    # learned from replies / yanıtlardan öğrenilenler
    source_customer_id: uuid.UUID | None = None
    destination_customer_id: uuid.UUID | None = None
    fraud_decision: str | None = None
    risk_score: int | None = None
    risk_level: str | None = None
    alert_id: uuid.UUID | None = None
    buffered_review: str | None = None
    reviewer_id: uuid.UUID | None = None
    ledger_entry_id: uuid.UUID | None = None
    compensation_entry_id: uuid.UUID | None = None
    # money movement flags / para hareketi bayrakları
    reserved: bool = False
    posted: bool = False
    settled: bool = False
    released: bool = False
    compensation_posted: bool = False
    # control flags / kontrol bayrakları
    cancel_requested: bool = False
    cancel_reason: str | None = None
    cancelling: bool = False
    stuck_from: SagaStatus | None = None
    stuck_reason: str | None = None

    def evolve(self, **changes: Any) -> SagaContext:
        return self.model_copy(update=changes)

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> SagaContext:
        return cls.model_validate(dict(data))

    @property
    def is_fx(self) -> bool:
        return self.destination_currency is not None and self.destination_currency != self.currency

    @property
    def destination_money(self) -> tuple[Decimal, str]:
        """What the destination account receives (or gives back in a reversal). / Hedef hesabın tutarı."""
        if self.is_fx and self.destination_amount is not None and self.destination_currency is not None:
            return self.destination_amount, self.destination_currency
        return self.amount, self.currency


@dataclass(frozen=True)
class PendingCommand:
    """The command the saga is waiting on, stored verbatim for re-sends. / Yeniden gönderim için saklanan komut."""

    event_type: str
    payload: Mapping[str, Any]
    key: str


@dataclass(frozen=True)
class SagaState:
    saga_id: uuid.UUID
    payment_id: uuid.UUID
    saga_type: SagaType
    status: SagaStatus
    current_step: SagaStep
    context: SagaContext
    attempts: int = 0
    failure_code: str | None = None
    failure_reason: str | None = None
    last_command: PendingCommand | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def evolve(self, **changes: Any) -> SagaState:
        return replace(self, **changes)


@dataclass(frozen=True)
class IncomingEvent:
    """A message delivered to the saga (command reply, payment event, review decision)."""

    event_type: str
    payload: Mapping[str, Any]
    event_id: uuid.UUID
    occurred_at: datetime
    causation_id: str | None = None


@dataclass(frozen=True)
class Emit:
    """A message to write to the outbox. ``tracked`` marks the command the saga now waits on.

    Outbox'a yazılacak mesaj. ``tracked`` sagadaki beklenen komutu işaretler.
    """

    event_type: str
    payload: Mapping[str, Any]
    key: str
    tracked: bool = False


@dataclass(frozen=True)
class StepLogEntry:
    step: str
    status: StepStatus
    service: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)
    reply_event_id: uuid.UUID | None = None
    #: True when the row should reference the tracked command emitted by the same decision.
    command: bool = False


@dataclass(frozen=True)
class Decision:
    """Result of one pure transition. / Tek bir saf geçişin sonucu.

    ``accepted=False`` means the incoming message did not change the saga (stale, duplicate, rejected);
    only the step-log rows (and possibly idempotent re-emits) are written.
    ``accepted=False`` gelen mesajın sagayı değiştirmediği anlamına gelir; yalnızca kayıtlar yazılır.
    """

    new_state: SagaState
    commands_to_emit: tuple[Emit, ...] = ()
    step_log: tuple[StepLogEntry, ...] = ()
    accepted: bool = True

    @property
    def tracked_command(self) -> Emit | None:
        return next((c for c in self.commands_to_emit if c.tracked), None)

    def emitted(self, event_type: str) -> list[Mapping[str, Any]]:
        """Payloads of emitted messages of one type (test/diagnostic helper)."""
        return [c.payload for c in self.commands_to_emit if c.event_type == event_type]

    @property
    def ignored(self) -> bool:
        return not self.accepted and any(e.status is StepStatus.IGNORED for e in self.step_log)


def jsonable(value: Any) -> Any:
    """Convert UUIDs, Decimals, enums and datetimes into JSON-safe values (money → string)."""
    if isinstance(value, Mapping):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return format_amount(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    return value
