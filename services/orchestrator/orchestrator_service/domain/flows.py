"""Data-driven saga flow definitions (ARCHITECTURE §6.1). / Veri güdümlü saga akış tanımları.

Every saga type is an ordered table of :class:`StepSpec` rows: which command to send, which replies are
expected, which payment status transitions surround the step and which money flag the step sets. The
generic engine (``engine.py``) walks these tables; it contains no per-saga-type branching for the happy
path.
Her saga tipi sıralı bir :class:`StepSpec` tablosudur: gönderilecek komut, beklenen yanıtlar, adımı
çevreleyen ödeme durum geçişleri ve adımın işaretlediği para bayrağı. Genel motor bu tabloları izler.

Money movement per saga type / Saga tipine göre para hareketi:

=================  ========================================================================
TRANSFER           reserve(src) → post(src DEBIT, dst CREDIT, ``PAY-<id>``) → capture(→ dst)
WITHDRAWAL         reserve(src) → post(src DEBIT, ``SYSTEM:CASH:<CUR>`` CREDIT) → capture(no dst)
DEPOSIT            post(``SYSTEM:CASH:<CUR>`` DEBIT, dst CREDIT) → credit(dst)
REVERSAL/transfer  reserve(original dst) → post_reversal(``REV-<id>``) → capture(→ original src)
REVERSAL/withdraw  post_reversal → credit(original src)
REVERSAL/deposit   reserve(original dst) → post_reversal → capture(no dst)
=================  ========================================================================
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any

from finflow_common import fx
from finflow_common.events.schemas import (
    CaptureFundsCommand,
    CreditFundsCommand,
    Direction,
    EntryType,
    EvaluatePaymentCommand,
    FraudDecision,
    LedgerLine,
    PaymentStatus,
    PaymentType,
    PostLedgerEntryCommand,
    PostLedgerReversalCommand,
    ReleaseFundsCommand,
    ReserveFundsCommand,
    SagaStep,
    SagaType,
    ValidatePaymentCommand,
    ledger_reference,
    reversal_operation_id,
    reversal_reference,
    system_cash_ref,
)
from pydantic import BaseModel

from orchestrator_service.domain.model import (
    ACCOUNT_SERVICE,
    FRAUD_SERVICE,
    LEDGER_SERVICE,
    SagaContext,
    SagaState,
)


class Verdict(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    PARK = "PARK"  # fraud REVIEW → wait for an analyst / analist kararı beklenir


@dataclass(frozen=True)
class Outcome:
    verdict: Verdict
    code: str | None = None
    reason: str | None = None
    details: Mapping[str, Any] = field(default_factory=dict)


Builder = Callable[[SagaState, SagaStep], BaseModel]
Learner = Callable[[SagaContext, Any], SagaContext]
Classifier = Callable[[str, Any], Outcome]
KeyFn = Callable[[SagaState], str]


@dataclass(frozen=True)
class StepSpec:
    """One row of a flow table. / Akış tablosunun bir satırı."""

    step: SagaStep
    service: str
    command: str
    build: Builder
    success: str
    failure: str | None = None
    on_enter: tuple[PaymentStatus, ...] = ()
    on_success: tuple[PaymentStatus, ...] = ()
    marks: str | None = None
    key_field: str | None = None
    expected_key: KeyFn | None = None
    classify: Classifier | None = None
    learn: Learner | None = None

    @property
    def replies(self) -> frozenset[str]:
        return frozenset(e for e in (self.success, self.failure) if e)

    def key_matches(self, state: SagaState, reply: Any) -> bool:
        """Defence in depth: the reply's natural key must be the one this saga uses."""
        if self.key_field is None or self.expected_key is None:
            return True
        return getattr(reply, self.key_field, None) == self.expected_key(state)

    def outcome(self, event_type: str, reply: Any) -> Outcome:
        if self.classify is not None:
            return self.classify(event_type, reply)
        if event_type == self.success:
            return Outcome(Verdict.SUCCESS)
        return Outcome(Verdict.FAILURE, code=getattr(reply, "reason_code", None) or "STEP_FAILED",
                       reason=getattr(reply, "reason", None) or f"{self.step} failed")


@dataclass(frozen=True)
class FlowSpec:
    name: str
    saga_type: SagaType
    steps: tuple[StepSpec, ...]
    requires: tuple[str, ...]
    #: Last step before which a cancellation is still honoured (None → not cancellable).
    #: İptalin hâlâ kabul edildiği son adım (None → iptal edilemez).
    point_of_no_return: SagaStep | None = None

    def step(self, step: SagaStep | str) -> StepSpec | None:
        return next((s for s in self.steps if s.step == step), None)

    def index(self, step: SagaStep | str) -> int:
        # AWAITING_REVIEW is a parked sub-state of FRAUD_CHECK. / AWAITING_REVIEW, FRAUD_CHECK'in alt durumudur.
        target = SagaStep.FRAUD_CHECK if step == SagaStep.AWAITING_REVIEW else step
        for i, s in enumerate(self.steps):
            if s.step == target:
                return i
        raise KeyError(f"{step} is not part of flow {self.name}")

    def next_after(self, step: SagaStep | str) -> StepSpec | None:
        i = self.index(step)
        return self.steps[i + 1] if i + 1 < len(self.steps) else None

    def cancellable_at(self, current: SagaStep | str) -> bool:
        """A cancellation request may be accepted while the saga is at ``current`` (before POST_LEDGER)."""
        if self.point_of_no_return is None:
            return False
        if current != SagaStep.AWAITING_REVIEW and self.step(current) is None:
            return False  # compensation steps are never cancellable / telafi adımları iptal edilemez
        return self.index(current) < self.index(self.point_of_no_return)

    def cancellable_before(self, next_step: SagaStep | str) -> bool:
        """A pending cancellation is honoured at the boundary before ``next_step`` (… up to POST_LEDGER)."""
        if self.point_of_no_return is None:
            return False
        return self.index(next_step) <= self.index(self.point_of_no_return)

    def missing(self, ctx: SagaContext) -> list[str]:
        return [f for f in self.requires if getattr(ctx, f) is None]


# ------------------------------------------------------------------------------------------ keys
def saga_operation_id(state: SagaState) -> str:
    """Reservation/capture key: ``<payment_id>`` forward, ``<payment_id>:reversal`` for reversals (§6.1)."""
    if state.saga_type == SagaType.REVERSAL:
        return reversal_operation_id(state.payment_id)
    return str(state.payment_id)


def forward_reference(state: SagaState) -> str:
    return ledger_reference(state.payment_id)


def compensation_reference(state: SagaState) -> str:
    return reversal_reference(state.payment_id)


def original_reference(state: SagaState) -> str:
    return state.context.original_ledger_reference or ledger_reference(state.payment_id)


# -------------------------------------------------------------------------------------- builders
def _base(state: SagaState, step: SagaStep) -> dict[str, Any]:
    return {"saga_id": state.saga_id, "payment_id": state.payment_id, "step": step}


def _build_validate(state: SagaState, step: SagaStep) -> BaseModel:
    c = state.context
    return ValidatePaymentCommand(**_base(state, step), payment_type=c.payment_type, initiator_id=c.initiator_id,
                                  source_account_id=c.source_account_id,
                                  destination_account_id=c.destination_account_id, amount=c.amount,
                                  currency=c.currency, destination_currency=c.destination_currency if c.is_fx else None)


def _build_evaluate(state: SagaState, step: SagaStep) -> BaseModel:
    c = state.context
    return EvaluatePaymentCommand(**_base(state, step), payment_type=c.payment_type, initiator_id=c.initiator_id,
                                  source_account_id=c.source_account_id,
                                  destination_account_id=c.destination_account_id, amount=c.amount,
                                  currency=c.currency, requested_at=c.requested_at)


def _source_money(c: SagaContext) -> tuple[Any, str]:
    return c.amount, c.currency


def _destination_money(c: SagaContext) -> tuple[Any, str]:
    return c.destination_money


def _build_reserve(account: Callable[[SagaContext], Any],
                   money: Callable[[SagaContext], tuple[Any, str]] = _source_money) -> Builder:
    def build(state: SagaState, step: SagaStep) -> BaseModel:
        c = state.context
        amount, currency = money(c)
        return ReserveFundsCommand(**_base(state, step), operation_id=saga_operation_id(state),
                                   account_id=account(c), amount=amount, currency=currency)

    return build


def _entry_type(payment_type: PaymentType) -> EntryType:
    return {
        PaymentType.TRANSFER: EntryType.TRANSFER,
        PaymentType.WALLET_TRANSFER: EntryType.TRANSFER,
        PaymentType.REFUND: EntryType.REFUND,
        PaymentType.WITHDRAWAL: EntryType.WITHDRAWAL,
        PaymentType.DEPOSIT: EntryType.DEPOSIT,
    }[PaymentType(payment_type)]


def transfer_lines(c: SagaContext) -> list[LedgerLine]:
    """Transfer: debit source, credit destination. / Transfer: kaynak borç, hedef alacak.

    Cross-currency: each currency balances on its own through the bank's FX position accounts, booked at the
    **mid** rate; the spread is FX revenue in the destination currency.
    Dövizli: her para birimi bankanın döviz pozisyon hesaplarıyla kendi içinde dengelenir (orta kurdan);
    marj hedef para biriminde kur geliridir.
    """
    if not c.is_fx:
        return [LedgerLine(account_ref=str(c.source_account_id), direction=Direction.DEBIT, amount=c.amount),
                LedgerLine(account_ref=str(c.destination_account_id), direction=Direction.CREDIT, amount=c.amount)]
    if c.fx_mid_rate is None or c.destination_amount is None or c.destination_currency is None:
        raise ValueError("cross-currency transfer without FX facts")
    src, dst = c.currency, c.destination_currency
    mid_value = fx.convert(c.amount, c.fx_mid_rate, dst)
    lines = [
        LedgerLine(account_ref=str(c.source_account_id), direction=Direction.DEBIT, amount=c.amount, currency=src),
        LedgerLine(account_ref=fx.fx_position_ref(src), direction=Direction.CREDIT, amount=c.amount, currency=src),
        LedgerLine(account_ref=fx.fx_position_ref(dst), direction=Direction.DEBIT, amount=mid_value, currency=dst),
        LedgerLine(account_ref=str(c.destination_account_id), direction=Direction.CREDIT,
                   amount=c.destination_amount, currency=dst),
    ]
    revenue = mid_value - c.destination_amount
    if revenue > 0:
        lines.append(LedgerLine(account_ref=fx.fx_revenue_ref(dst), direction=Direction.CREDIT, amount=revenue,
                                currency=dst))
    return lines


def withdrawal_lines(c: SagaContext) -> list[LedgerLine]:
    """Withdrawal: debit source, credit the cash account. / Para çekme: kaynak borç, kasa alacak."""
    return [LedgerLine(account_ref=str(c.source_account_id), direction=Direction.DEBIT, amount=c.amount),
            LedgerLine(account_ref=system_cash_ref(c.currency), direction=Direction.CREDIT, amount=c.amount)]


def deposit_lines(c: SagaContext) -> list[LedgerLine]:
    """Deposit: debit the cash account, credit destination. / Para yatırma: kasa borç, hedef alacak."""
    return [LedgerLine(account_ref=system_cash_ref(c.currency), direction=Direction.DEBIT, amount=c.amount),
            LedgerLine(account_ref=str(c.destination_account_id), direction=Direction.CREDIT, amount=c.amount)]


def _build_post_entry(lines: Callable[[SagaContext], list[LedgerLine]]) -> Builder:
    def build(state: SagaState, step: SagaStep) -> BaseModel:
        c = state.context
        return PostLedgerEntryCommand(
            **_base(state, step), reference=forward_reference(state), entry_type=_entry_type(c.payment_type),
            currency=c.currency, description=c.description or f"{c.payment_type} {state.payment_id}",
            lines=lines(c),
        )

    return build


def _build_post_reversal(state: SagaState, step: SagaStep) -> BaseModel:
    c = state.context
    if state.saga_type == SagaType.REVERSAL:
        reason = c.reversal_reason or "Payment reversal"
    else:
        reason = f"Compensation: {state.failure_code or 'saga failure'}"
    return PostLedgerReversalCommand(**_base(state, step), reference=compensation_reference(state),
                                     original_reference=original_reference(state), reason=reason)


def _build_capture(destination: Callable[[SagaContext], Any],
                   credit: Callable[[SagaContext], tuple[Any, str]] | None = None) -> Builder:
    """``credit`` gives the amount/currency to credit when it differs from the reservation (FX only)."""

    def build(state: SagaState, step: SagaStep) -> BaseModel:
        c = state.context
        extra: dict[str, Any] = {}
        if credit is not None and c.is_fx:
            amount, currency = credit(c)
            extra = {"destination_amount": amount, "destination_currency": currency}
        return CaptureFundsCommand(**_base(state, step), operation_id=saga_operation_id(state),
                                   destination_account_id=destination(c), **extra)

    return build


def _build_credit(account: Callable[[SagaContext], Any]) -> Builder:
    def build(state: SagaState, step: SagaStep) -> BaseModel:
        c = state.context
        return CreditFundsCommand(**_base(state, step), operation_id=saga_operation_id(state),
                                  account_id=account(c), amount=c.amount, currency=c.currency)

    return build


def _build_release(state: SagaState, step: SagaStep) -> BaseModel:
    reason = "Cancelled by request" if state.context.cancelling else (state.failure_code or "Saga compensation")
    return ReleaseFundsCommand(**_base(state, step), operation_id=saga_operation_id(state), reason=reason)


def _source(c: SagaContext) -> Any:
    return c.source_account_id


def _destination(c: SagaContext) -> Any:
    return c.destination_account_id


def _nobody(_: SagaContext) -> None:
    return None


# ------------------------------------------------------------------------------ classify / learn
def _classify_fraud(event_type: str, reply: Any) -> Outcome:
    details = {"decision": str(reply.decision), "risk_score": reply.risk_score, "risk_level": str(reply.risk_level),
               "assessment_id": str(reply.assessment_id),
               "alert_id": str(reply.alert_id) if reply.alert_id else None}
    if reply.decision == FraudDecision.APPROVE:
        return Outcome(Verdict.SUCCESS, details=details)
    if reply.decision == FraudDecision.REVIEW:
        return Outcome(Verdict.PARK, details=details)
    # Scores stay in staff-only step details, never in the customer-facing reason.
    # Skorlar yalnızca personelin gördüğü adım ayrıntılarında kalır.
    return Outcome(Verdict.FAILURE, code="FRAUD_REJECTED", reason="Payment rejected by fraud screening",
                   details=details)


def _learn_accounts(ctx: SagaContext, reply: Any) -> SagaContext:
    return ctx.evolve(
        source_customer_id=reply.source.customer_id if reply.source else ctx.source_customer_id,
        destination_customer_id=reply.destination.customer_id if reply.destination else ctx.destination_customer_id,
    )


def _learn_fraud(ctx: SagaContext, reply: Any) -> SagaContext:
    return ctx.evolve(fraud_decision=str(reply.decision), risk_score=reply.risk_score,
                      risk_level=str(reply.risk_level), alert_id=reply.alert_id,
                      buffered_review=ctx.buffered_review if reply.decision == FraudDecision.REVIEW else None)


def _learn_entry(ctx: SagaContext, reply: Any) -> SagaContext:
    return ctx.evolve(ledger_entry_id=getattr(reply, "entry_id", None))


def _learn_compensation_entry(ctx: SagaContext, reply: Any) -> SagaContext:
    return ctx.evolve(compensation_entry_id=getattr(reply, "entry_id", None))


# ----------------------------------------------------------------------------------- step table
VALIDATE = StepSpec(SagaStep.VALIDATE_ACCOUNTS, ACCOUNT_SERVICE, "account.validate_payment", _build_validate,
                    "account.validated", "account.validation_failed", on_enter=(PaymentStatus.VALIDATING,),
                    learn=_learn_accounts)
FRAUD = StepSpec(SagaStep.FRAUD_CHECK, FRAUD_SERVICE, "fraud.evaluate_payment", _build_evaluate, "fraud.checked",
                 None, on_enter=(PaymentStatus.FRAUD_CHECK,), classify=_classify_fraud, learn=_learn_fraud)
RESERVE_SOURCE = StepSpec(SagaStep.RESERVE_FUNDS, ACCOUNT_SERVICE, "account.reserve_funds", _build_reserve(_source),
                          "funds.reserved", "funds.reservation_failed", on_success=(PaymentStatus.FUNDS_RESERVED,),
                          marks="reserved", key_field="operation_id", expected_key=saga_operation_id)
_POST = StepSpec(SagaStep.POST_LEDGER, LEDGER_SERVICE, "ledger.post_entry", _build_post_entry(transfer_lines),
                 "ledger.posted", "ledger.posting_failed", on_enter=(PaymentStatus.PROCESSING,), marks="posted",
                 key_field="reference", expected_key=forward_reference, learn=_learn_entry)
POST_TRANSFER = _POST
POST_WITHDRAWAL = replace(_POST, build=_build_post_entry(withdrawal_lines))
POST_DEPOSIT = replace(_POST, build=_build_post_entry(deposit_lines))
_CAPTURE = StepSpec(SagaStep.CAPTURE_FUNDS, ACCOUNT_SERVICE, "account.capture_funds",
                    _build_capture(_destination, _destination_money),
                    "funds.captured", "funds.capture_failed", marks="settled", key_field="operation_id",
                    expected_key=saga_operation_id)
CAPTURE_TO_DESTINATION = _CAPTURE
CAPTURE_NO_DESTINATION = replace(_CAPTURE, build=_build_capture(_nobody))
_CREDIT = StepSpec(SagaStep.CREDIT_FUNDS, ACCOUNT_SERVICE, "account.credit_funds", _build_credit(_destination),
                   "funds.credited", "funds.credit_failed", marks="settled", key_field="operation_id",
                   expected_key=saga_operation_id)
CREDIT_DESTINATION = _CREDIT

# Reversal steps / Ters kayıt adımları
REV_RESERVE_DESTINATION = replace(RESERVE_SOURCE, build=_build_reserve(_destination, _destination_money),
                                  on_enter=(PaymentStatus.REVERSING,), on_success=())
REV_POST = StepSpec(SagaStep.POST_REVERSAL, LEDGER_SERVICE, "ledger.post_reversal", _build_post_reversal,
                    "ledger.posted", "ledger.posting_failed", marks="posted", key_field="reference",
                    expected_key=compensation_reference, learn=_learn_entry)
REV_POST_FIRST = replace(REV_POST, on_enter=(PaymentStatus.REVERSING,))
REV_CAPTURE_INTO_SOURCE = replace(_CAPTURE, build=_build_capture(_source, _source_money))
REV_CAPTURE_NO_DESTINATION = replace(_CAPTURE, build=_build_capture(_nobody))
REV_CREDIT_SOURCE = replace(_CREDIT, build=_build_credit(_source))

# Compensation steps / Telafi adımları
RELEASE = StepSpec(SagaStep.RELEASE_FUNDS, ACCOUNT_SERVICE, "account.release_funds", _build_release,
                   "funds.released", None, marks="released", key_field="operation_id",
                   expected_key=saga_operation_id)
COMPENSATE_LEDGER = StepSpec(SagaStep.POST_REVERSAL, LEDGER_SERVICE, "ledger.post_reversal", _build_post_reversal,
                             "ledger.posted", "ledger.posting_failed", marks="compensation_posted",
                             key_field="reference", expected_key=compensation_reference,
                             learn=_learn_compensation_entry)
COMPENSATIONS: dict[SagaStep, StepSpec] = {SagaStep.RELEASE_FUNDS: RELEASE, SagaStep.POST_REVERSAL: COMPENSATE_LEDGER}

# ----------------------------------------------------------------------------------- flow table
TRANSFER_FLOW = FlowSpec("TRANSFER", SagaType.TRANSFER,
                         (VALIDATE, FRAUD, RESERVE_SOURCE, POST_TRANSFER, CAPTURE_TO_DESTINATION),
                         requires=("source_account_id", "destination_account_id"),
                         point_of_no_return=SagaStep.POST_LEDGER)
WITHDRAWAL_FLOW = FlowSpec("WITHDRAWAL", SagaType.WITHDRAWAL,
                           (VALIDATE, FRAUD, RESERVE_SOURCE, POST_WITHDRAWAL, CAPTURE_NO_DESTINATION),
                           requires=("source_account_id",), point_of_no_return=SagaStep.POST_LEDGER)
DEPOSIT_FLOW = FlowSpec("DEPOSIT", SagaType.DEPOSIT, (VALIDATE, FRAUD, POST_DEPOSIT, CREDIT_DESTINATION),
                        requires=("destination_account_id",), point_of_no_return=SagaStep.POST_LEDGER)
REVERSAL_OF_TRANSFER = FlowSpec("REVERSAL_OF_TRANSFER", SagaType.REVERSAL,
                                (REV_RESERVE_DESTINATION, REV_POST, REV_CAPTURE_INTO_SOURCE),
                                requires=("source_account_id", "destination_account_id"))
REVERSAL_OF_WITHDRAWAL = FlowSpec("REVERSAL_OF_WITHDRAWAL", SagaType.REVERSAL, (REV_POST_FIRST, REV_CREDIT_SOURCE),
                                  requires=("source_account_id",))
REVERSAL_OF_DEPOSIT = FlowSpec("REVERSAL_OF_DEPOSIT", SagaType.REVERSAL,
                               (REV_RESERVE_DESTINATION, REV_POST, REV_CAPTURE_NO_DESTINATION),
                               requires=("destination_account_id",))

_FORWARD_FLOWS = {SagaType.TRANSFER: TRANSFER_FLOW, SagaType.WITHDRAWAL: WITHDRAWAL_FLOW,
                  SagaType.DEPOSIT: DEPOSIT_FLOW}
_REVERSAL_FLOWS = {
    PaymentType.TRANSFER: REVERSAL_OF_TRANSFER,
    PaymentType.WALLET_TRANSFER: REVERSAL_OF_TRANSFER,
    PaymentType.REFUND: REVERSAL_OF_TRANSFER,
    PaymentType.WITHDRAWAL: REVERSAL_OF_WITHDRAWAL,
    PaymentType.DEPOSIT: REVERSAL_OF_DEPOSIT,
}


def flow_for(saga_type: SagaType | str, payment_type: PaymentType | str) -> FlowSpec:
    if SagaType(saga_type) == SagaType.REVERSAL:
        return _REVERSAL_FLOWS[PaymentType(payment_type)]
    return _FORWARD_FLOWS[SagaType(saga_type)]


def flow_of(state: SagaState) -> FlowSpec:
    return flow_for(state.saga_type, state.context.payment_type)


def service_of(command_type: str) -> str | None:
    prefix = command_type.split(".", 1)[0]
    return {"account": ACCOUNT_SERVICE, "ledger": LEDGER_SERVICE, "fraud": FRAUD_SERVICE}.get(prefix)
