"""Reply matching: stale, duplicate, replayed and unexpected messages are IGNORED. / Yanıt eşleştirme."""

from __future__ import annotations

import uuid

import pytest
from finflow_common.events.schemas import PaymentType, SagaStatus, SagaStep

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import (
    IncomingEvent,
    InvalidSagaOperation,
    SagaContext,
    StepStatus,
    saga_type_for,
)
from tests.support.builders import (
    NOW,
    Parties,
    event,
    fire,
    payment_request,
    reply,
    reply_payload,
    review,
    start,
    start_reversal,
    transitions,
)


def _at_reserve():
    s0 = start(PaymentType.TRANSFER).new_state
    return fire(fire(s0, "account.validated").new_state, "fraud.checked").new_state


def test_reply_for_another_step_is_ignored_and_state_unchanged():
    s = _at_reserve()
    stale = event("account.validated", {**reply_payload(s, "funds.reserved"), "step": "VALIDATE_ACCOUNTS"})
    d = engine.advance(s, stale, now=NOW)
    assert d.ignored and d.new_state == s and d.commands_to_emit == ()
    assert d.step_log[0].details["reason"] == "STEP_MISMATCH" and d.step_log[0].reply_event_id == stale.event_id


def test_duplicate_reply_after_progress_is_ignored():
    s = _at_reserve()
    first = reply(s, "funds.reserved")
    d1 = engine.advance(s, first, now=NOW)
    assert d1.accepted and d1.new_state.current_step == SagaStep.POST_LEDGER
    redelivered = IncomingEvent(first.event_type, first.payload, uuid.uuid4(), NOW)  # re-emitted, new id
    d2 = engine.advance(d1.new_state, redelivered, now=NOW)
    assert d2.ignored and d2.new_state == d1.new_state and not d2.emitted("ledger.post_entry")


def test_reply_to_terminal_saga_is_ignored():
    s = _at_reserve()
    failed = fire(s, "funds.reservation_failed").new_state
    d = engine.advance(failed, reply(s, "funds.reserved"), now=NOW)
    assert d.ignored and d.step_log[0].details["reason"] == "SAGA_TERMINAL"


def test_unexpected_reply_type_for_current_step_is_ignored():
    s = _at_reserve()
    payload = {"saga_id": str(s.saga_id), "payment_id": str(s.payment_id), "step": "RESERVE_FUNDS",
               "operation_id": str(s.payment_id), "source_account_id": str(uuid.uuid4()), "amount": "200.00",
               "currency": "USD"}
    d = engine.advance(s, event("funds.captured", payload), now=NOW)
    assert d.ignored and d.step_log[0].details["reason"] == "UNEXPECTED_REPLY"


def test_reply_with_foreign_operation_id_is_ignored():
    s = _at_reserve()
    d = engine.advance(s, reply(s, "funds.reserved", operation_id="someone-else"), now=NOW)
    assert d.ignored and d.step_log[0].details["reason"] == "KEY_MISMATCH"


def test_participant_reply_while_awaiting_review_is_ignored():
    s0 = start(PaymentType.TRANSFER).new_state
    at_fraud = fire(s0, "account.validated").new_state
    check = reply(at_fraud, "fraud.checked", decision="REVIEW")
    parked = engine.advance(at_fraud, check, now=NOW).new_state
    replay = IncomingEvent(check.event_type, check.payload, uuid.uuid4(), NOW)
    d = engine.advance(parked, replay, now=NOW)
    assert d.ignored and d.step_log[0].details["reason"] == "STEP_MISMATCH"
    forged = IncomingEvent(check.event_type, {**check.payload, "step": "AWAITING_REVIEW"}, uuid.uuid4(), NOW)
    d2 = engine.advance(parked, forged, now=NOW)
    assert d2.ignored and d2.step_log[0].details["reason"] == "STATUS_NOT_EXPECTING_REPLY"


def test_review_decisions_out_of_place_are_ignored():
    s = _at_reserve()
    assert review(s, "APPROVE").step_log[0].details["reason"] == "STATUS_NOT_EXPECTING_REVIEW"
    rev = start_reversal(PaymentType.TRANSFER).new_state
    assert review(rev, "APPROVE").step_log[0].details["reason"] == "NOT_APPLICABLE"
    at_fraud = fire(start(PaymentType.TRANSFER).new_state, "account.validated").new_state
    assert review(at_fraud, "APPROVE", saga_id=uuid.uuid4()).step_log[0].details["reason"] == "SAGA_MISMATCH"
    buffered = review(at_fraud, "APPROVE").new_state
    assert review(buffered, "REJECT").ignored  # only one buffered decision


def test_ledger_reply_without_step_is_matched_by_reference():
    s0 = start(PaymentType.TRANSFER).new_state
    s = fire(fire(fire(s0, "account.validated").new_state, "fraud.checked").new_state, "funds.reserved").new_state
    payload = reply_payload(s, "ledger.posted")
    payload.pop("step")
    d = engine.advance(s, event("ledger.posted", payload), now=NOW)
    assert d.accepted and d.new_state.current_step == SagaStep.CAPTURE_FUNDS
    compensating = fire(d.new_state, "funds.capture_failed").new_state
    rev = reply_payload(compensating, "ledger.posted")
    rev.pop("step")
    d2 = engine.advance(compensating, event("ledger.posted", rev), now=NOW)
    assert d2.accepted and d2.new_state.current_step == SagaStep.RELEASE_FUNDS
    odd = {**rev, "reference": "OTHER-1"}
    assert engine.advance(compensating, event("ledger.posted", odd), now=NOW).ignored


def test_unsupported_event_is_ignored():
    s = _at_reserve()
    d = engine.advance(s, event("account.created", {"account_id": str(uuid.uuid4())}), now=NOW)
    assert d.ignored and d.step_log[0].details["reason"] == "UNSUPPORTED_EVENT"


def test_duplicate_request_for_running_saga_is_ignored_without_side_effects():
    p = Parties()
    s = start(PaymentType.TRANSFER, p).new_state
    dup = event("payment.requested", payment_request(PaymentType.TRANSFER, p).model_dump(mode="json"))
    d = engine.advance(s, dup, now=NOW)
    assert d.ignored and transitions(d) == [] and d.new_state == s
    assert d.step_log[0].details["reason"] == "DUPLICATE_REQUEST"


def test_duplicate_request_for_terminal_sagas_re_emits_the_final_payment_status():
    p = Parties()
    s0 = start(PaymentType.TRANSFER, p).new_state
    failed = fire(s0, "account.validation_failed").new_state
    dup = event("payment.requested", payment_request(PaymentType.TRANSFER, p).model_dump(mode="json"))
    assert transitions(engine.on_duplicate_request(failed, dup, now=NOW)) == ["FAILED"]
    s1 = fire(s0, "account.validated").new_state
    done = fire(fire(fire(fire(s1, "fraud.checked").new_state, "funds.reserved").new_state,
                     "ledger.posted").new_state, "funds.captured").new_state
    assert transitions(engine.on_duplicate_request(done, dup, now=NOW)) == ["COMPLETED"]
    cancelled = fire(engine.advance(s0, event("payment.cancellation_requested", {
        "payment_id": str(p.payment_id), "requested_by": str(p.initiator)}), now=NOW).new_state,
        "account.validated").new_state
    assert transitions(engine.on_duplicate_request(cancelled, dup, now=NOW)) == ["CANCELLED"]
    rev = start_reversal(PaymentType.TRANSFER, p).new_state
    rev_failed = fire(rev, "funds.reservation_failed").new_state
    assert transitions(engine.on_duplicate_request(rev_failed, dup, now=NOW)) == ["COMPLETED"]
    rev_done = fire(fire(fire(rev, "funds.reserved").new_state, "ledger.posted").new_state,
                    "funds.captured").new_state
    assert transitions(engine.on_duplicate_request(rev_done, dup, now=NOW)) == ["REVERSED"]


def test_late_valid_reply_resumes_a_stuck_saga():
    s = _at_reserve()
    stuck = engine.on_timeout(s.evolve(attempts=8), max_attempts=8, now=NOW).new_state
    assert stuck.status == SagaStatus.STUCK and stuck.failure_code == "MAX_ATTEMPTS_EXCEEDED"
    d = fire(stuck, "funds.reserved")
    assert d.new_state.status == SagaStatus.RUNNING and d.new_state.failure_code is None
    assert d.new_state.context.stuck_from is None and d.new_state.current_step == SagaStep.POST_LEDGER
    assert engine.advance(stuck, reply(s, "funds.reserved", operation_id="x"), now=NOW).new_state == stuck


def test_retry_stuck_requires_stuck_status():
    s = _at_reserve()
    with pytest.raises(InvalidSagaOperation, match="STUCK"):
        engine.retry_stuck(s, now=NOW)
    with pytest.raises(InvalidSagaOperation, match="no command"):
        engine.retry_stuck(s.evolve(status=SagaStatus.STUCK, last_command=None), now=NOW)


def test_context_round_trips_through_json_with_money_as_string():
    s = _at_reserve()
    data = s.context.to_json()
    assert data["amount"] == "200.00" and isinstance(data["amount"], str)
    assert SagaContext.from_json(data) == s.context
    assert saga_type_for("WALLET_TRANSFER").value == "TRANSFER"


def test_ignored_rows_publish_no_state_change():
    s = _at_reserve()
    d = engine.advance(s, reply(s, "funds.reserved", step="POST_LEDGER"), now=NOW)
    assert d.ignored and not d.emitted("saga.state_changed")
    assert d.step_log[0].status is StepStatus.IGNORED
