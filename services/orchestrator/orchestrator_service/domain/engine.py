"""Generic, data-driven saga engine: ``advance(state, event) -> Decision`` (pure, no I/O).

Genel, veri güdümlü saga motoru: ``advance(durum, olay) -> Karar`` (saf, G/Ç yok).

Rules / Kurallar (ARCHITECTURE §6):

* **Reply matching** – a reply is accepted only if its ``step`` equals ``current_step``, its type is one the
  step expects, its natural key (``operation_id`` / ``reference``) is this saga's, and the saga status
  expects it. Anything else is recorded as ``IGNORED`` (stale, duplicated or replayed).
  **Yanıt eşleştirme** – yanıt yalnızca ``step`` alanı ``current_step`` ile aynıysa, tipi beklenen tiplerden
  biriyse, doğal anahtarı bu sagaya aitse ve saga durumu bunu bekliyorsa kabul edilir; aksi hâlde ``IGNORED``.
* **Compensation** – whatever moved must be undone before the saga ends unsuccessfully: a posted entry is
  reversed (``ledger.post_reversal``), then a held reservation is released (``account.release_funds``).
  **Telafi** – saga başarısız bitmeden önce yapılan her şey geri alınır: önce deftere işlenen kayıt ters
  çevrilir, sonra tutulan rezervasyon serbest bırakılır.
* **Cancellation** – honoured only at a step boundary before ``POST_LEDGER``; afterwards it is rejected and
  the saga continues. / **İptal** yalnızca ``POST_LEDGER`` öncesindeki adım sınırında kabul edilir.
* **Timeouts never imply failure** – they re-send the identical command; after the attempt budget the saga
  becomes ``STUCK`` for an operator. / **Zaman aşımı asla başarısızlık değildir** – aynı komut yeniden gönderilir.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime
from typing import Any

from finflow_common.events.catalog import EVENT_TYPES
from finflow_common.events.schemas import (
    FraudReviewed,
    NotificationRequested,
    PaymentCancellationRequested,
    PaymentRequested,
    PaymentReversalRequested,
    PaymentStatus,
    ReviewDecision,
    SagaStateChanged,
    SagaStatus,
    SagaStep,
    SagaType,
    TransitionPaymentStatusCommand,
    ledger_reference,
    reversal_reference,
)
from finflow_common.money import format_amount

from orchestrator_service.domain.flows import (
    COMPENSATE_LEDGER,
    COMPENSATIONS,
    RELEASE,
    FlowSpec,
    Outcome,
    StepSpec,
    Verdict,
    flow_for,
    flow_of,
    service_of,
)
from orchestrator_service.domain.model import (
    CANCEL_STEP,
    FRAUD_SERVICE,
    TIMED_STATUSES,
    Decision,
    Emit,
    IncomingEvent,
    InvalidSagaOperation,
    PendingCommand,
    SagaContext,
    SagaState,
    StepLogEntry,
    StepStatus,
    jsonable,
    saga_type_for,
)

REPLY_EVENT_TYPES = frozenset({
    "account.validated", "account.validation_failed", "funds.reserved", "funds.reservation_failed",
    "funds.released", "funds.captured", "funds.capture_failed", "funds.credited", "funds.credit_failed",
    "ledger.posted", "ledger.posting_failed", "fraud.checked",
})
REQUEST_EVENT_TYPES = frozenset({"payment.requested", "payment.reversal_requested"})


# ============================================================================== draft (builder)
class _Draft:
    """Mutable scratchpad used while computing one decision. / Tek karar hesaplanırken kullanılan taslak."""

    def __init__(self, state: SagaState, *, reply_event_id: uuid.UUID | None = None) -> None:
        self.state = state
        self.reply_event_id = reply_event_id
        self.commands: list[Emit] = []
        self.log: list[StepLogEntry] = []

    @property
    def ctx(self) -> SagaContext:
        return self.state.context

    def update(self, **changes: Any) -> None:
        self.state = self.state.evolve(**changes)

    def update_ctx(self, **changes: Any) -> None:
        self.state = self.state.evolve(context=self.state.context.evolve(**changes))

    def record(self, step: str, status: StepStatus, service: str | None = None,
               details: dict[str, Any] | None = None, *, reply: bool = False, command: bool = False) -> None:
        self.log.append(StepLogEntry(step=str(step), status=status, service=service,
                                     details=jsonable(details or {}),
                                     reply_event_id=self.reply_event_id if reply else None, command=command))

    def transition(self, to_status: PaymentStatus, step: SagaStep, *, reason_code: str | None = None,
                   reason: str | None = None, ledger_ref: str | None = None) -> None:
        cmd = TransitionPaymentStatusCommand(saga_id=self.state.saga_id, payment_id=self.state.payment_id,
                                             to_status=to_status, step=step, reason_code=reason_code,
                                             reason=reason, ledger_reference=ledger_ref)
        self.commands.append(Emit("payment.transition_status", cmd.model_dump(mode="json"),
                                  str(self.state.payment_id)))

    def notify(self, customer_id: uuid.UUID | None, template: str, *, receiving: bool = False,
               **params: Any) -> None:
        """``receiving=True`` uses the amount the destination account sees (FX transfers). / Alıcının tutarı."""
        if customer_id is None:
            return
        c = self.ctx
        amount, currency = c.destination_money if receiving else (c.amount, c.currency)
        base = {"payment_type": str(c.payment_type), "amount": format_amount(amount, currency),
                "currency": currency}
        msg = NotificationRequested(customer_id=customer_id, template=template, payment_id=self.state.payment_id,
                                    params=jsonable({**base, **{k: v for k, v in params.items() if v is not None}}))
        self.commands.append(Emit("notification.requested", msg.model_dump(mode="json"), str(customer_id)))

    def start(self, spec: StepSpec, status: SagaStatus) -> None:
        """Send the step's command and wait for its reply. / Adım komutunu gönder ve yanıtı bekle."""
        payload = spec.build(self.state, spec.step).model_dump(mode="json")
        key = str(self.state.payment_id)
        self.update(status=status, current_step=spec.step, attempts=0,
                    last_command=PendingCommand(spec.command, payload, key))
        self.commands.append(Emit(spec.command, payload, key, tracked=True))
        self.record(spec.step, StepStatus.STARTED, spec.service, {"command": spec.command}, command=True)

    def decision(self, *, accepted: bool = True) -> Decision:
        return Decision(new_state=self.state, commands_to_emit=tuple(self.commands), step_log=tuple(self.log),
                        accepted=accepted)


def _finalize(decision: Decision, now: datetime) -> Decision:
    """Append one ``saga.state_changed`` per meaningful step-log row (IGNORED rows are not state changes)."""
    s = decision.new_state
    events = tuple(
        Emit("saga.state_changed",
             SagaStateChanged(saga_id=s.saga_id, payment_id=s.payment_id, saga_type=s.saga_type, status=s.status,
                              step=e.step, step_status=str(e.status), service=e.service, attempts=s.attempts,
                              details=dict(e.details), occurred_at=now).model_dump(mode="json"),
             str(s.payment_id))
        for e in decision.step_log if e.status is not StepStatus.IGNORED
    )
    return replace(decision, commands_to_emit=decision.commands_to_emit + events)


def _ignore(state: SagaState, event: IncomingEvent, reason: str, *, step: str | None = None,
            **details: Any) -> Decision:
    draft = _Draft(state, reply_event_id=event.event_id)
    draft.record(step or state.current_step, StepStatus.IGNORED,
                 details={"reason": reason, "event_type": event.event_type, **details}, reply=True)
    return draft.decision(accepted=False)


# ===================================================================================== start
def start_payment_saga(request: PaymentRequested, *, saga_id: uuid.UUID, now: datetime,
                       event_id: uuid.UUID | None = None) -> Decision:
    """Create a TRANSFER / WITHDRAWAL / DEPOSIT saga for ``payment.requested``. / Ödeme sagasını başlat."""
    saga_type = saga_type_for(request.payment_type)
    flow = flow_for(saga_type, request.payment_type)
    ctx = SagaContext(payment_type=request.payment_type, initiator_id=request.initiator_id, amount=request.amount,
                      currency=request.currency, requested_at=request.requested_at,
                      source_account_id=request.source_account_id,
                      destination_account_id=request.destination_account_id, description=request.description,
                      original_payment_id=request.original_payment_id,
                      destination_amount=request.destination_amount,
                      destination_currency=request.destination_currency, fx_rate=request.fx_rate,
                      fx_mid_rate=request.fx_mid_rate)
    state = SagaState(saga_id=saga_id, payment_id=request.payment_id, saga_type=saga_type,
                      status=SagaStatus.RUNNING, current_step=flow.steps[0].step, context=ctx)
    draft = _Draft(state, reply_event_id=event_id)
    missing = flow.missing(ctx)
    if missing:
        # CREATED → FAILED is not a legal payment transition, so VALIDATING is entered first.
        # CREATED → FAILED geçerli bir geçiş değildir; önce VALIDATING'e geçilir.
        draft.transition(PaymentStatus.VALIDATING, SagaStep.VALIDATE_ACCOUNTS)
        draft.update(failure_code="INVALID_PAYMENT_REQUEST",
                     failure_reason=f"Missing required field(s): {', '.join(missing)}")
        draft.record(SagaStep.VALIDATE_ACCOUNTS, StepStatus.FAILED, details={"missing": missing}, reply=True)
        _finish_unsuccessful(draft)
    else:
        _enter(draft, flow, flow.steps[0])
    return _finalize(draft.decision(), now)


def start_reversal_saga(request: PaymentReversalRequested, *, saga_id: uuid.UUID, now: datetime,
                        event_id: uuid.UUID | None = None, source_customer_id: uuid.UUID | None = None,
                        destination_customer_id: uuid.UUID | None = None) -> Decision:
    """Create a REVERSAL saga for ``payment.reversal_requested``. / Ters kayıt sagasını başlat."""
    flow = flow_for(SagaType.REVERSAL, request.payment_type)
    ctx = SagaContext(payment_type=request.payment_type, initiator_id=request.initiator_id, amount=request.amount,
                      currency=request.currency, source_account_id=request.source_account_id,
                      destination_account_id=request.destination_account_id,
                      original_ledger_reference=request.ledger_reference, reversal_reason=request.reason,
                      requested_by=request.requested_by, source_customer_id=source_customer_id,
                      destination_customer_id=destination_customer_id,
                      destination_amount=request.destination_amount,
                      destination_currency=request.destination_currency)
    state = SagaState(saga_id=saga_id, payment_id=request.payment_id, saga_type=SagaType.REVERSAL,
                      status=SagaStatus.RUNNING, current_step=flow.steps[0].step, context=ctx)
    draft = _Draft(state, reply_event_id=event_id)
    missing = flow.missing(ctx)
    if missing:
        draft.update(failure_code="INVALID_REVERSAL_REQUEST",
                     failure_reason=f"Missing required field(s): {', '.join(missing)}")
        draft.record(flow.steps[0].step, StepStatus.FAILED, details={"missing": missing}, reply=True)
        _finish_unsuccessful(draft)
    else:
        _enter(draft, flow, flow.steps[0])
    return _finalize(draft.decision(), now)


def on_duplicate_request(state: SagaState, event: IncomingEvent, *, now: datetime | None = None) -> Decision:
    """A second ``payment.requested`` / ``payment.reversal_requested`` (new event id) for an existing saga.

    Aynı saga için ikinci istek: yok sayılır; saga bitmişse son ödeme durumu idempotent olarak yeniden
    gönderilir (ödeme ``REVERSING`` gibi bir ara durumda takılı kalmasın).
    """
    draft = _Draft(state, reply_event_id=event.event_id)
    draft.record(state.current_step, StepStatus.IGNORED,
                 details={"reason": "DUPLICATE_REQUEST", "event_type": event.event_type}, reply=True)
    if state.is_terminal:
        _reemit_terminal_status(draft)
    return _finalize(draft.decision(accepted=False), now or event.occurred_at)


def _reemit_terminal_status(draft: _Draft) -> None:
    s, c = draft.state, draft.ctx
    reversal = s.saga_type == SagaType.REVERSAL
    if s.status == SagaStatus.COMPLETED:
        if reversal:
            draft.transition(PaymentStatus.REVERSED, SagaStep.COMPLETE, reason=c.reversal_reason)
        else:
            draft.transition(PaymentStatus.COMPLETED, SagaStep.COMPLETE, ledger_ref=ledger_reference(s.payment_id))
    elif s.status == SagaStatus.CANCELLED:
        draft.transition(PaymentStatus.CANCELLED, SagaStep.FAIL, reason_code="CANCELLED", reason=c.cancel_reason)
    elif reversal:
        draft.transition(PaymentStatus.COMPLETED, SagaStep.FAIL, reason_code="REVERSAL_FAILED",
                         reason=_reversal_failure_reason(s),
                         ledger_ref=c.original_ledger_reference or ledger_reference(s.payment_id))
    else:
        draft.transition(PaymentStatus.FAILED, SagaStep.FAIL, reason_code=s.failure_code, reason=s.failure_reason)


# =================================================================================== advance
def advance(state: SagaState, event: IncomingEvent, *, now: datetime | None = None) -> Decision:
    """Apply one incoming message to a saga. / Bir sagaya gelen tek bir mesajı uygula."""
    now = now or event.occurred_at
    if event.event_type in REPLY_EVENT_TYPES:
        handler = _on_reply
    elif event.event_type == "fraud.reviewed":
        handler = _on_fraud_reviewed
    elif event.event_type == "payment.cancellation_requested":
        handler = _on_cancellation
    elif event.event_type in REQUEST_EVENT_TYPES:
        return on_duplicate_request(state, event, now=now)
    else:
        return _finalize(_ignore(state, event, "UNSUPPORTED_EVENT"), now)

    # A STUCK saga is handled as the status it was stuck in: a late but valid reply resumes it.
    # STUCK saga, takıldığı durum gibi işlenir: geç gelen geçerli bir yanıt sagayı sürdürür.
    working = _unstick(state) if state.status == SagaStatus.STUCK else state
    decision = handler(working, event)
    if not decision.accepted:
        decision = replace(decision, new_state=state)
    elif state.status == SagaStatus.STUCK and decision.tracked_command is None \
            and decision.new_state.status in TIMED_STATUSES:
        # Only remembered a flag (cancellation / early review): nothing was sent, so the saga stays STUCK.
        # Yalnızca bir bayrak kaydedildi (iptal / erken inceleme): komut gönderilmedi, saga STUCK kalır.
        ns = decision.new_state
        decision = replace(decision, new_state=ns.evolve(
            status=SagaStatus.STUCK, failure_code=state.failure_code, failure_reason=state.failure_reason,
            context=ns.context.evolve(stuck_from=state.context.stuck_from, stuck_reason=state.context.stuck_reason)))
    return _finalize(decision, now)


def _unstick(state: SagaState) -> SagaState:
    c = state.context
    resume = SagaStatus(c.stuck_from) if c.stuck_from else SagaStatus.RUNNING
    changes: dict[str, Any] = {"status": resume, "context": c.evolve(stuck_from=None, stuck_reason=None)}
    if resume == SagaStatus.RUNNING or state.failure_code == c.stuck_reason:
        changes.update(failure_code=None, failure_reason=None)
    return state.evolve(**changes)


def _parse(event: IncomingEvent) -> Any:
    return EVENT_TYPES[event.event_type].model.model_validate(dict(event.payload))


def _reply_step(event_type: str, reply: Any) -> str | None:
    step = getattr(reply, "step", None)
    if step is None and event_type.startswith("ledger."):
        ref = getattr(reply, "reference", "") or ""
        if ref.startswith("REV-"):
            step = SagaStep.POST_REVERSAL
        elif ref.startswith("PAY-"):
            step = SagaStep.POST_LEDGER
    return str(step) if step is not None else None


def _on_reply(state: SagaState, event: IncomingEvent) -> Decision:
    reply = _parse(event)
    reply_step = _reply_step(event.event_type, reply)
    if state.is_terminal:
        return _ignore(state, event, "SAGA_TERMINAL", reply_step=reply_step)
    if reply_step != state.current_step:
        return _ignore(state, event, "STEP_MISMATCH", reply_step=reply_step)
    flow = flow_of(state)
    if state.status == SagaStatus.RUNNING:
        spec = flow.step(state.current_step)
    elif state.status == SagaStatus.COMPENSATING:
        spec = COMPENSATIONS.get(SagaStep(state.current_step))
    else:  # AWAITING_REVIEW waits for an analyst, not for a participant reply
        return _ignore(state, event, "STATUS_NOT_EXPECTING_REPLY", status=str(state.status))
    if spec is None or event.event_type not in spec.replies:
        return _ignore(state, event, "UNEXPECTED_REPLY", reply_step=reply_step)
    if not spec.key_matches(state, reply):
        return _ignore(state, event, "KEY_MISMATCH", key=getattr(reply, spec.key_field or "", None))

    outcome = spec.outcome(event.event_type, reply)
    draft = _Draft(state, reply_event_id=event.event_id)
    if state.status == SagaStatus.COMPENSATING:
        _compensation_reply(draft, spec, outcome, reply)
    elif outcome.verdict is Verdict.SUCCESS:
        _step_succeeded(draft, flow, spec, outcome, reply)
    elif outcome.verdict is Verdict.PARK:
        _park(draft, flow, spec, outcome, reply)
    else:
        _step_failed(draft, spec, outcome)
    return draft.decision()


def _learn(draft: _Draft, spec: StepSpec, reply: Any) -> None:
    ctx = spec.learn(draft.ctx, reply) if spec.learn else draft.ctx
    if spec.marks:
        ctx = ctx.evolve(**{spec.marks: True})
    draft.update(context=ctx)


def _success_details(spec: StepSpec, outcome: Outcome, reply: Any) -> dict[str, Any]:
    details: dict[str, Any] = dict(outcome.details)
    for name in ("operation_id", "reference", "entry_id", "reservation_id", "released"):
        value = getattr(reply, name, None)
        if value is not None:
            details[name] = value
    return details


def _step_succeeded(draft: _Draft, flow: FlowSpec, spec: StepSpec, outcome: Outcome, reply: Any) -> None:
    _learn(draft, spec, reply)
    draft.record(spec.step, StepStatus.SUCCEEDED, spec.service, _success_details(spec, outcome, reply), reply=True)
    for status in spec.on_success:
        draft.transition(status, spec.step)
    _enter(draft, flow, flow.next_after(spec.step))


def _enter(draft: _Draft, flow: FlowSpec, spec: StepSpec | None) -> None:
    """Move to the next forward step (step boundary). / Bir sonraki adıma geç (adım sınırı)."""
    if spec is None:
        _complete(draft)
        return
    # Step boundary: a pending cancellation wins over any step up to and including POST_LEDGER.
    # Adım sınırı: bekleyen iptal, POST_LEDGER dahil olmak üzere önceki adımlara üstün gelir.
    if draft.ctx.cancel_requested and flow.cancellable_before(spec.step):
        _cancel(draft)
        return
    for status in spec.on_enter:
        draft.transition(status, spec.step)
    draft.start(spec, SagaStatus.RUNNING)


def _park(draft: _Draft, flow: FlowSpec, spec: StepSpec, outcome: Outcome, reply: Any) -> None:
    """Fraud REVIEW: park the saga until an analyst decides (no timeout). / İnceleme: analist kararına kadar beklet."""
    buffered = draft.ctx.buffered_review
    _learn(draft, spec, reply)
    draft.record(spec.step, StepStatus.SUCCEEDED, spec.service, dict(outcome.details), reply=True)
    if draft.ctx.cancel_requested:
        if buffered:
            # Close the buffered review step so the step log stays consistent (found by the property test).
            # Bekletilen inceleme adımını kapat; adım günlüğü tutarlı kalsın (özellik testiyle bulundu).
            draft.update_ctx(buffered_review=None)
            draft.record(SagaStep.AWAITING_REVIEW, StepStatus.CANCELLED, FRAUD_SERVICE,
                         {"buffered_decision": buffered, "reason": "cancelled before the buffered review was applied"},
                         reply=True)
        _cancel(draft)
        return
    if buffered:
        # The analyst decision overtook fraud.checked (different topics are not ordered).
        # Analist kararı fraud.checked'ten önce geldi (farklı topic'ler arasında sıra yoktur).
        draft.update_ctx(buffered_review=None)
        _apply_review(draft, flow, ReviewDecision(buffered), buffered=True)
        return
    draft.update(status=SagaStatus.AWAITING_REVIEW, current_step=SagaStep.AWAITING_REVIEW, attempts=0,
                 last_command=None)
    draft.record(SagaStep.AWAITING_REVIEW, StepStatus.STARTED, FRAUD_SERVICE,
                 {"alert_id": draft.ctx.alert_id, "risk_level": draft.ctx.risk_level})
    draft.notify(draft.ctx.initiator_id, "FRAUD_REVIEW")


def _apply_review(draft: _Draft, flow: FlowSpec, decision: ReviewDecision, *, buffered: bool = False) -> None:
    details = {"decision": str(decision), "reviewer_id": draft.ctx.reviewer_id, "buffered": buffered}
    if decision == ReviewDecision.APPROVE:
        draft.record(SagaStep.AWAITING_REVIEW, StepStatus.SUCCEEDED, FRAUD_SERVICE, details, reply=True)
        _enter(draft, flow, flow.next_after(SagaStep.FRAUD_CHECK))
        return
    draft.record(SagaStep.AWAITING_REVIEW, StepStatus.FAILED, FRAUD_SERVICE, details, reply=True)
    draft.update(failure_code="FRAUD_REJECTED", failure_reason="Payment rejected after manual fraud review")
    _compensate_or_finish(draft)


def _step_failed(draft: _Draft, spec: StepSpec, outcome: Outcome) -> None:
    draft.record(spec.step, StepStatus.FAILED, spec.service,
                 {"reason_code": outcome.code, "reason": outcome.reason, **outcome.details}, reply=True)
    draft.update(failure_code=outcome.code, failure_reason=outcome.reason)
    _compensate_or_finish(draft)


def _compensate_or_finish(draft: _Draft) -> None:
    """Compute the next compensation from the money flags. / Para bayraklarından sıradaki telafiyi hesapla.

    Forward saga / İleri saga:   posted → post_reversal;  then reserved → release;  then FAILED/CANCELLED.
    Reversal saga / Ters saga:   reserved (not posted) → release → FAILED (payment back to COMPLETED);
                                 reversal posted but not settled → STUCK (a reversal entry cannot be undone
                                 without a new contract – an operator must finish it).
                                 Ters kayıt işlendi ama tahsil edilemedi → STUCK (operatör tamamlamalı).
    """
    s, c = draft.state, draft.ctx
    if s.saga_type == SagaType.REVERSAL:
        if c.posted and not c.settled:
            _stuck(draft, "REVERSAL_SETTLEMENT_FAILED",
                   "Reversal entry posted but funds could not be settled; manual intervention required")
            return
        if c.reserved and not c.released and not c.settled:
            draft.start(RELEASE, SagaStatus.COMPENSATING)
            return
        _finish_unsuccessful(draft)
        return
    if c.posted and not c.compensation_posted and not c.settled:
        draft.start(COMPENSATE_LEDGER, SagaStatus.COMPENSATING)
        return
    if c.reserved and not c.released and not c.settled:
        draft.start(RELEASE, SagaStatus.COMPENSATING)
        return
    _finish_unsuccessful(draft)


def _compensation_reply(draft: _Draft, spec: StepSpec, outcome: Outcome, reply: Any) -> None:
    if outcome.verdict is Verdict.SUCCESS:
        _learn(draft, spec, reply)
        draft.record(spec.step, StepStatus.COMPENSATED, spec.service, _success_details(spec, outcome, reply),
                     reply=True)
        _compensate_or_finish(draft)
        return
    # A compensation itself failed (e.g. the reversal entry was rejected): never guess – escalate.
    # Telafinin kendisi başarısız oldu: tahmin yürütme, operatöre yükselt.
    draft.record(spec.step, StepStatus.FAILED, spec.service, {"reason_code": outcome.code, "reason": outcome.reason},
                 reply=True)
    _stuck(draft, "COMPENSATION_FAILED", f"{spec.step} failed: {outcome.code}: {outcome.reason}")


def _stuck(draft: _Draft, reason_code: str, message: str) -> None:
    s = draft.state
    draft.update(status=SagaStatus.STUCK,
                 context=s.context.evolve(stuck_from=s.status, stuck_reason=reason_code),
                 failure_code=s.failure_code or reason_code, failure_reason=s.failure_reason or message)
    draft.record(s.current_step, StepStatus.STUCK, service_of(s.last_command.event_type) if s.last_command else None,
                 {"reason": reason_code, "message": message, "attempts": s.attempts})


def _complete(draft: _Draft) -> None:
    s, c = draft.state, draft.ctx
    draft.update(status=SagaStatus.COMPLETED, current_step=SagaStep.COMPLETE, failure_code=None,
                 failure_reason=None)
    if s.saga_type == SagaType.REVERSAL:
        draft.transition(PaymentStatus.REVERSED, SagaStep.COMPLETE, reason=c.reversal_reason)
        draft.notify(c.initiator_id, "PAYMENT_REVERSED", reason=c.reversal_reason)
        if c.destination_customer_id and c.destination_customer_id != c.initiator_id:
            draft.notify(c.destination_customer_id, "PAYMENT_REVERSED", receiving=True, reason=c.reversal_reason)
        draft.record(SagaStep.COMPLETE, StepStatus.SUCCEEDED, details={"reversal_reference":
                                                                         reversal_reference(s.payment_id)})
        return
    ref = ledger_reference(s.payment_id)
    draft.transition(PaymentStatus.COMPLETED, SagaStep.COMPLETE, ledger_ref=ref)
    draft.notify(c.initiator_id, "PAYMENT_COMPLETED", ledger_reference=ref)
    if c.destination_customer_id and c.destination_customer_id != c.initiator_id:
        draft.notify(c.destination_customer_id, "PAYMENT_RECEIVED", receiving=True, ledger_reference=ref)
    draft.record(SagaStep.COMPLETE, StepStatus.SUCCEEDED, details={"ledger_reference": ref})


def _reversal_failure_reason(s: SagaState) -> str:
    return f"{s.failure_code or 'REVERSAL_FAILED'}: {s.failure_reason or 'reversal could not be completed'}"


def _finish_unsuccessful(draft: _Draft) -> None:
    """Terminal state after all compensations are done. / Tüm telafiler bittikten sonraki son durum."""
    s, c = draft.state, draft.ctx
    if c.cancelling:
        draft.update(status=SagaStatus.CANCELLED, current_step=SagaStep.FAIL)
        draft.transition(PaymentStatus.CANCELLED, SagaStep.FAIL, reason_code="CANCELLED", reason=c.cancel_reason)
        draft.record(CANCEL_STEP, StepStatus.SUCCEEDED, details={"reason": c.cancel_reason})
        return
    if c.cancel_requested:
        # The pending cancellation was overtaken by a failure. / Bekleyen iptal bir hatayla geçersiz kaldı.
        draft.record(CANCEL_STEP, StepStatus.FAILED, details={"reason": "SUPERSEDED_BY_FAILURE"})
    draft.update(status=SagaStatus.FAILED, current_step=SagaStep.FAIL)
    details = {"failure_code": s.failure_code, "failure_reason": s.failure_reason}
    if s.saga_type == SagaType.REVERSAL:
        # A failed reversal leaves the original payment COMPLETED. / Başarısız ters kayıt ödemeyi COMPLETED bırakır.
        draft.transition(PaymentStatus.COMPLETED, SagaStep.FAIL, reason_code="REVERSAL_FAILED",
                         reason=_reversal_failure_reason(s),
                         ledger_ref=c.original_ledger_reference or ledger_reference(s.payment_id))
    else:
        draft.transition(PaymentStatus.FAILED, SagaStep.FAIL, reason_code=s.failure_code, reason=s.failure_reason)
        draft.notify(c.initiator_id, "PAYMENT_FAILED", reason_code=s.failure_code, reason=s.failure_reason)
    draft.record(SagaStep.FAIL, StepStatus.FAILED, details=details)


def _cancel(draft: _Draft) -> None:
    """Honour a cancellation at a step boundary: release first if funds are held. / İptali uygula."""
    reason = draft.ctx.cancel_reason or "Cancellation requested"
    draft.update(context=draft.ctx.evolve(cancelling=True), failure_code="CANCELLED", failure_reason=reason)
    if draft.ctx.reserved and not draft.ctx.released:
        draft.start(RELEASE, SagaStatus.COMPENSATING)
        return
    _finish_unsuccessful(draft)


# ======================================================================= fraud review / cancel
def _on_fraud_reviewed(state: SagaState, event: IncomingEvent) -> Decision:
    review = FraudReviewed.model_validate(dict(event.payload))
    if state.saga_type == SagaType.REVERSAL:
        return _ignore(state, event, "NOT_APPLICABLE")
    if state.is_terminal:
        return _ignore(state, event, "SAGA_TERMINAL")
    if review.saga_id is not None and review.saga_id != state.saga_id:
        return _ignore(state, event, "SAGA_MISMATCH")
    flow = flow_of(state)
    draft = _Draft(state, reply_event_id=event.event_id)
    if state.status == SagaStatus.AWAITING_REVIEW:
        draft.update(status=SagaStatus.RUNNING)
        draft.update_ctx(reviewer_id=review.reviewer_id)
        _apply_review(draft, flow, review.decision)
        return draft.decision()
    if (state.status == SagaStatus.RUNNING and state.current_step == SagaStep.FRAUD_CHECK
            and not state.context.buffered_review):
        draft.update_ctx(buffered_review=str(review.decision), reviewer_id=review.reviewer_id)
        draft.record(SagaStep.AWAITING_REVIEW, StepStatus.STARTED, FRAUD_SERVICE,
                     {"buffered_decision": str(review.decision),
                      "note": "review decision arrived before fraud.checked; applied when the assessment arrives"},
                     reply=True)
        return draft.decision()
    return _ignore(state, event, "STATUS_NOT_EXPECTING_REVIEW", status=str(state.status))


def _on_cancellation(state: SagaState, event: IncomingEvent) -> Decision:
    request = PaymentCancellationRequested.model_validate(dict(event.payload))
    if state.saga_type == SagaType.REVERSAL:
        return _ignore(state, event, "NOT_APPLICABLE", step=CANCEL_STEP)
    if state.is_terminal:
        return _ignore(state, event, "SAGA_TERMINAL", step=CANCEL_STEP)
    if state.context.cancel_requested or state.context.cancelling:
        return _ignore(state, event, "DUPLICATE_CANCELLATION", step=CANCEL_STEP)
    flow = flow_of(state)
    reason = request.reason or "Cancellation requested"
    details = {"requested_by": request.requested_by, "reason": reason, "current_step": state.current_step}
    draft = _Draft(state, reply_event_id=event.event_id)
    if state.status == SagaStatus.AWAITING_REVIEW:
        # Nothing is in flight while parked: this is a step boundary, cancel now.
        # Bekletilirken işlemde komut yoktur: bu bir adım sınırıdır, hemen iptal et.
        draft.update_ctx(cancel_requested=True, cancel_reason=reason)
        draft.record(SagaStep.AWAITING_REVIEW, StepStatus.CANCELLED, FRAUD_SERVICE, details, reply=True)
        _cancel(draft)
        return draft.decision()
    if state.status == SagaStatus.RUNNING and flow.cancellable_at(state.current_step):
        # A command is in flight: remember the request, honour it at the next boundary.
        # Bir komut işlemde: isteği hatırla, bir sonraki adım sınırında uygula.
        draft.update_ctx(cancel_requested=True, cancel_reason=reason)
        draft.record(CANCEL_STEP, StepStatus.STARTED,
                     details={**details, "note": "honoured at the next step boundary"}, reply=True)
        return draft.decision()
    why = "ALREADY_COMPENSATING" if state.status == SagaStatus.COMPENSATING else "PAST_POINT_OF_NO_RETURN"
    draft.record(CANCEL_STEP, StepStatus.REJECTED, details={**details, "reason": why, "requested_reason": reason},
                 reply=True)
    return draft.decision(accepted=False)


# =========================================================================== timeouts / retry
def on_timeout(state: SagaState, *, max_attempts: int, now: datetime) -> Decision:
    """No reply before ``next_retry_at``: re-send the identical command, or give up as STUCK.

    ``next_retry_at`` öncesinde yanıt yok: aynı komutu yeniden gönder ya da STUCK olarak bırak.
    A timeout never means the step failed (the ledger may have posted). / Zaman aşımı adımın başarısız
    olduğu anlamına gelmez.
    """
    if state.status not in TIMED_STATUSES or state.last_command is None:
        return Decision(new_state=state, accepted=False)
    draft = _Draft(state)
    cmd = state.last_command
    if state.attempts >= max_attempts:
        _stuck(draft, "MAX_ATTEMPTS_EXCEEDED",
               f"No reply to {cmd.event_type} for step {state.current_step} after {state.attempts} re-sends")
        return _finalize(draft.decision(), now)
    draft.update(attempts=state.attempts + 1)
    draft.commands.append(Emit(cmd.event_type, cmd.payload, cmd.key, tracked=True))
    draft.record(state.current_step, StepStatus.RETRIED, service_of(cmd.event_type),
                 {"attempt": state.attempts + 1, "command": cmd.event_type}, command=True)
    return _finalize(draft.decision(), now)


def retry_stuck(state: SagaState, *, now: datetime) -> Decision:
    """Operator action: resume a STUCK saga by re-sending its current command with a fresh budget.

    Operatör işlemi: STUCK sagayı mevcut komutu yeniden göndererek ve deneme sayacını sıfırlayarak sürdür.
    """
    if state.status != SagaStatus.STUCK:
        raise InvalidSagaOperation(f"Only STUCK sagas can be retried (status is {state.status})")
    if state.last_command is None:
        raise InvalidSagaOperation("Saga has no command to re-send")
    resumed = _unstick(state).evolve(attempts=0)
    draft = _Draft(resumed)
    cmd = resumed.last_command
    assert cmd is not None  # noqa: S101 - checked above
    draft.commands.append(Emit(cmd.event_type, cmd.payload, cmd.key, tracked=True))
    draft.record(resumed.current_step, StepStatus.RETRIED, service_of(cmd.event_type),
                 {"manual": True, "command": cmd.event_type, "resumed_status": str(resumed.status)}, command=True)
    return _finalize(draft.decision(), now)

