"""Event and command payload contracts (schema version 1).

Olay ve komut içerik sözleşmeleri (şema sürümü 1).

Rules / Kurallar:
* Amounts are strings on the wire (``MoneyAmount``), never floats. / Tutarlar metin olarak taşınır.
* Consumers are tolerant readers: unknown fields are ignored. / Tüketiciler bilinmeyen alanları yok sayar.
* Breaking changes require a new ``schema_version`` and a new model. / Kırıcı değişiklik yeni sürüm gerektirir.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from finflow_common.fx import FxRateValue
from finflow_common.money import BalanceAmount, CurrencyCode, MoneyAmount, PositiveAmount


# --------------------------------------------------------------------------------------------------
# Shared enums / Ortak numaralandırmalar
# --------------------------------------------------------------------------------------------------
class Role(StrEnum):
    CUSTOMER = "CUSTOMER"
    OPERATOR = "OPERATOR"
    FRAUD_ANALYST = "FRAUD_ANALYST"
    AUDITOR = "AUDITOR"
    ADMIN = "ADMIN"


class AccountType(StrEnum):
    CHECKING = "CHECKING"
    SAVINGS = "SAVINGS"
    WALLET = "WALLET"


class AccountStatus(StrEnum):
    ACTIVE = "ACTIVE"
    FROZEN = "FROZEN"
    CLOSED = "CLOSED"


class PaymentType(StrEnum):
    TRANSFER = "TRANSFER"
    WALLET_TRANSFER = "WALLET_TRANSFER"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    REFUND = "REFUND"


class PaymentStatus(StrEnum):
    CREATED = "CREATED"
    VALIDATING = "VALIDATING"
    FRAUD_CHECK = "FRAUD_CHECK"
    FUNDS_RESERVED = "FUNDS_RESERVED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    REVERSING = "REVERSING"
    REVERSED = "REVERSED"
    CANCELLED = "CANCELLED"


class SagaType(StrEnum):
    TRANSFER = "TRANSFER"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    REVERSAL = "REVERSAL"


class SagaStatus(StrEnum):
    RUNNING = "RUNNING"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    COMPENSATING = "COMPENSATING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    STUCK = "STUCK"


class SagaStep(StrEnum):
    VALIDATE_ACCOUNTS = "VALIDATE_ACCOUNTS"
    FRAUD_CHECK = "FRAUD_CHECK"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    RESERVE_FUNDS = "RESERVE_FUNDS"
    POST_LEDGER = "POST_LEDGER"
    CAPTURE_FUNDS = "CAPTURE_FUNDS"
    CREDIT_FUNDS = "CREDIT_FUNDS"
    COMPLETE = "COMPLETE"
    RELEASE_FUNDS = "RELEASE_FUNDS"
    POST_REVERSAL = "POST_REVERSAL"
    FAIL = "FAIL"


class Direction(StrEnum):
    DEBIT = "DEBIT"
    CREDIT = "CREDIT"


class EntryType(StrEnum):
    TRANSFER = "TRANSFER"
    DEPOSIT = "DEPOSIT"
    WITHDRAWAL = "WITHDRAWAL"
    REFUND = "REFUND"
    REVERSAL = "REVERSAL"
    FX_REVALUATION = "FX_REVALUATION"


class RiskLevel(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class FraudDecision(StrEnum):
    APPROVE = "APPROVE"
    REVIEW = "REVIEW"
    REJECT = "REJECT"


class ReviewDecision(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"


class AuditOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    DENIED = "DENIED"
    FAILURE = "FAILURE"


def system_cash_ref(currency: str) -> str:
    """Ledger account reference of the simulated external cash account. / Simüle kasa hesabı referansı."""
    return f"SYSTEM:CASH:{currency.upper()}"


def ledger_reference(payment_id: uuid.UUID | str) -> str:
    return f"PAY-{payment_id}"


def reversal_reference(payment_id: uuid.UUID | str) -> str:
    return f"REV-{payment_id}"


def reversal_operation_id(payment_id: uuid.UUID | str) -> str:
    return f"{payment_id}:reversal"


class Payload(BaseModel):
    model_config = ConfigDict(extra="ignore", use_enum_values=False)


class SagaPayload(Payload):
    """Fields carried by every saga command and reply. / Her saga komutu ve yanıtında bulunan alanlar."""

    saga_id: uuid.UUID
    payment_id: uuid.UUID
    step: SagaStep


# --------------------------------------------------------------------------------------------------
# Identity / account domain events
# --------------------------------------------------------------------------------------------------
class CustomerRegistered(Payload):
    customer_id: uuid.UUID
    role: Role = Role.CUSTOMER
    registered_at: datetime


class AccountCreated(Payload):
    account_id: uuid.UUID
    customer_id: uuid.UUID
    account_number: str
    account_type: AccountType
    currency: CurrencyCode
    overdraft_limit: MoneyAmount = Field(default=Decimal("0"))
    status: AccountStatus = AccountStatus.ACTIVE
    created_at: datetime
    # Legal entity of the banking group that keeps the account's books (ADR-0015); older events → "finflow".
    # Hesabın defterini tutan grup şirketi (ADR-0015); eski olaylar → "finflow".
    tenant: str = Field(default="finflow", min_length=1, max_length=32, pattern=r"^[a-z][a-z0-9-]*$")


class AccountStatusChanged(Payload):
    account_id: uuid.UUID
    customer_id: uuid.UUID
    from_status: AccountStatus
    to_status: AccountStatus
    reason: str | None = None
    changed_by: uuid.UUID | None = None
    changed_at: datetime


# --------------------------------------------------------------------------------------------------
# Payment events (published by payment-service)
# --------------------------------------------------------------------------------------------------
class PaymentRequested(Payload):
    payment_id: uuid.UUID
    payment_type: PaymentType
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    description: str | None = None
    original_payment_id: uuid.UUID | None = None
    requested_at: datetime
    # Cross-currency transfers only (all four set or none). / Yalnızca dövizli transferlerde (dördü birlikte).
    destination_amount: PositiveAmount | None = None
    destination_currency: CurrencyCode | None = None
    fx_rate: FxRateValue | None = None
    fx_mid_rate: FxRateValue | None = None


class PaymentReversalRequested(Payload):
    payment_id: uuid.UUID
    payment_type: PaymentType
    requested_by: uuid.UUID
    reason: str
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    ledger_reference: str
    destination_amount: PositiveAmount | None = None  # cross-currency originals / dövizli asıl ödemeler
    destination_currency: CurrencyCode | None = None


class PaymentCancellationRequested(Payload):
    payment_id: uuid.UUID
    requested_by: uuid.UUID
    reason: str | None = None


class PaymentLifecycleEvent(Payload):
    """Payload of ``payment.status_changed`` and the specific lifecycle topics."""

    payment_id: uuid.UUID
    payment_type: PaymentType
    from_status: PaymentStatus | None = None
    to_status: PaymentStatus
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    reason_code: str | None = None
    reason: str | None = None
    ledger_reference: str | None = None
    created_at: datetime | None = None
    changed_at: datetime
    destination_amount: PositiveAmount | None = None
    destination_currency: CurrencyCode | None = None


# --------------------------------------------------------------------------------------------------
# Commands (published by orchestrator) / Komutlar
# --------------------------------------------------------------------------------------------------
class ValidatePaymentCommand(SagaPayload):
    payment_type: PaymentType
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    destination_currency: CurrencyCode | None = None  # set for cross-currency transfers / dövizli transferde


class ReserveFundsCommand(SagaPayload):
    operation_id: str
    account_id: uuid.UUID
    amount: PositiveAmount
    currency: CurrencyCode
    expires_at: datetime | None = None


class ReleaseFundsCommand(SagaPayload):
    operation_id: str
    reason: str | None = None


class CaptureFundsCommand(SagaPayload):
    operation_id: str
    destination_account_id: uuid.UUID | None = None
    # Cross-currency: credit the destination with this amount (the reservation stays in the source currency).
    # Dövizli: hedef hesaba bu tutar yatırılır (rezervasyon kaynak para biriminde kalır).
    destination_amount: PositiveAmount | None = None
    destination_currency: CurrencyCode | None = None


class CreditFundsCommand(SagaPayload):
    operation_id: str
    account_id: uuid.UUID
    amount: PositiveAmount
    currency: CurrencyCode


class LedgerLine(Payload):
    account_ref: str  # account UUID or SYSTEM:CASH:<CUR> / SYSTEM:FX:<CUR> / SYSTEM:FX_REVENUE:<CUR>
    direction: Direction
    amount: PositiveAmount
    currency: CurrencyCode | None = None  # defaults to the entry currency / varsayılan: kaydın para birimi

    @model_serializer(mode="wrap")
    def _omit_default_currency(self, handler: Any) -> Any:
        """Single-currency lines keep the original wire format (no ``currency`` key). / Eski format korunur."""
        data = handler(self)
        if isinstance(data, dict) and data.get("currency") is None:
            data.pop("currency", None)
        return data


class PostLedgerEntryCommand(SagaPayload):
    reference: str
    entry_type: EntryType
    currency: CurrencyCode
    description: str | None = None
    lines: list[LedgerLine] = Field(min_length=2)


class PostLedgerReversalCommand(SagaPayload):
    reference: str
    original_reference: str
    reason: str | None = None


class EvaluatePaymentCommand(SagaPayload):
    payment_type: PaymentType
    initiator_id: uuid.UUID
    source_account_id: uuid.UUID | None = None
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    requested_at: datetime


class TransitionPaymentStatusCommand(Payload):
    saga_id: uuid.UUID
    payment_id: uuid.UUID
    to_status: PaymentStatus
    step: SagaStep | None = None
    reason_code: str | None = None
    reason: str | None = None
    ledger_reference: str | None = None


class NotificationRequested(Payload):
    customer_id: uuid.UUID
    template: str  # PAYMENT_COMPLETED, PAYMENT_RECEIVED, PAYMENT_FAILED, PAYMENT_REVERSED, FRAUD_REVIEW
    payment_id: uuid.UUID | None = None
    channels: list[str] = Field(default_factory=lambda: ["IN_APP", "EMAIL"])
    params: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------------------------------
# Replies / facts from participants / Katılımcı yanıtları
# --------------------------------------------------------------------------------------------------
class AccountSnapshot(Payload):
    account_id: uuid.UUID
    customer_id: uuid.UUID
    currency: CurrencyCode
    status: AccountStatus
    account_type: AccountType


class AccountsValidated(SagaPayload):
    source: AccountSnapshot | None = None
    destination: AccountSnapshot | None = None


class FailureReply(SagaPayload):
    reason_code: str
    reason: str


class AccountValidationFailed(FailureReply):
    pass


class FundsReserved(SagaPayload):
    operation_id: str
    reservation_id: uuid.UUID
    account_id: uuid.UUID
    amount: PositiveAmount
    currency: CurrencyCode
    available_balance_after: BalanceAmount


class FundsReservationFailed(FailureReply):
    operation_id: str
    account_id: uuid.UUID


class FundsReleased(SagaPayload):
    operation_id: str
    account_id: uuid.UUID | None = None
    amount: MoneyAmount = Field(default=Decimal("0"))
    currency: CurrencyCode | None = None
    released: bool  # False when there was nothing to release (idempotent no-op)


class FundsCaptured(SagaPayload):
    operation_id: str
    source_account_id: uuid.UUID
    destination_account_id: uuid.UUID | None = None
    amount: PositiveAmount
    currency: CurrencyCode
    destination_amount: PositiveAmount | None = None
    destination_currency: CurrencyCode | None = None


class FundsCaptureFailed(FailureReply):
    operation_id: str


class FundsCredited(SagaPayload):
    operation_id: str
    account_id: uuid.UUID
    amount: PositiveAmount
    currency: CurrencyCode


class FundsCreditFailed(FailureReply):
    operation_id: str
    account_id: uuid.UUID


class PostedLine(Payload):
    account_ref: str
    ledger_account_id: uuid.UUID
    customer_id: uuid.UUID | None = None
    direction: Direction
    amount: PositiveAmount
    balance_after: BalanceAmount | None = None
    currency: CurrencyCode | None = None  # per-line currency (FX entries) / satır para birimi


class LedgerPosted(Payload):
    saga_id: uuid.UUID | None = None
    payment_id: uuid.UUID | None = None
    step: SagaStep | None = None
    entry_id: uuid.UUID
    reference: str
    entry_type: EntryType
    currency: CurrencyCode
    reverses_reference: str | None = None
    posted_at: datetime
    lines: list[PostedLine]


class LedgerPostingFailed(FailureReply):
    reference: str


class RuleHit(Payload):
    rule: str
    score: int
    description: str
    description_tr: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class FraudChecked(SagaPayload):
    assessment_id: uuid.UUID
    risk_score: int = Field(ge=0, le=100)
    risk_level: RiskLevel
    decision: FraudDecision
    anomaly_score: float | None = None  # model score, not money / para değil, model skoru
    model_version: str | None = None
    rule_hits: list[RuleHit] = Field(default_factory=list)
    alert_id: uuid.UUID | None = None


class FraudReviewed(Payload):
    payment_id: uuid.UUID
    alert_id: uuid.UUID
    saga_id: uuid.UUID | None = None
    decision: ReviewDecision
    reviewer_id: uuid.UUID
    notes: str | None = None
    reviewed_at: datetime


class SagaStateChanged(Payload):
    saga_id: uuid.UUID
    payment_id: uuid.UUID
    saga_type: SagaType
    status: SagaStatus
    step: str
    step_status: str
    service: str | None = None
    attempts: int = 0
    details: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class NotificationSent(Payload):
    notification_id: uuid.UUID
    customer_id: uuid.UUID
    channel: str
    template: str
    payment_id: uuid.UUID | None = None
    sent_at: datetime


class AuditRecorded(Payload):
    audit_id: uuid.UUID
    service: str
    actor_id: uuid.UUID | None = None
    actor_role: str | None = None
    action: str
    resource_type: str
    resource_id: str | None = None
    outcome: AuditOutcome = AuditOutcome.SUCCESS
    ip: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime


class ReconciliationCompleted(Payload):
    report_id: uuid.UUID
    status: str  # BALANCED | DISCREPANCIES | ERROR
    discrepancy_count: int
    run_at: datetime
