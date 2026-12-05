"""Cancellation at every step boundary, pure. / Her adım sınırında iptal, saf testler.

Honoured only before POST_LEDGER (release first if funds are held); rejected afterwards.
Yalnızca POST_LEDGER öncesinde kabul edilir (fon tutuluyorsa önce serbest bırakılır); sonrasında reddedilir.
"""

from __future__ import annotations

from finflow_common.events.schemas import PaymentType, SagaStatus, SagaStep

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import CANCEL_STEP, StepStatus
from tests.support.builders import NOW, Parties, cancel, fire, review, start, tracked_type, transitions


def _transfer_states(p=None):
    p = p or Parties()
    s0 = start(PaymentType.TRANSFER, p).new_state                    # VALIDATE_ACCOUNTS
    s1 = fire(s0, "account.validated").new_state                     # FRAUD_CHECK
    s2 = fire(s1, "fraud.checked").new_state                         # RESERVE_FUNDS
    s3 = fire(s2, "funds.reserved").new_state                        # POST_LEDGER
    s4 = fire(s3, "ledger.posted").new_state                         # CAPTURE_FUNDS
    s5 = fire(s4, "funds.captured").new_state                        # COMPLETED
    return [s0, s1, s2, s3, s4, s5]


def test_cancel_during_validation_is_honoured_at_the_next_boundary():
    s0 = _transfer_states()[0]
    flagged = cancel(s0)
    assert flagged.accepted and flagged.tracked_command is None and transitions(flagged) == []
    assert flagged.new_state.context.cancel_requested
    assert (flagged.step_log[0].step, flagged.step_log[0].status) == (CANCEL_STEP, StepStatus.STARTED)
    d = fire(flagged.new_state, "account.validated")
    assert d.new_state.status == SagaStatus.CANCELLED and d.tracked_command is None
    assert not d.emitted("fraud.evaluate_payment")
    t = d.emitted("payment.transition_status")[0]
    assert (t["to_status"], t["reason"]) == ("CANCELLED", "changed my mind")
    assert (d.step_log[-1].step, d.step_log[-1].status) == (CANCEL_STEP, StepStatus.SUCCEEDED)


def test_cancel_during_fraud_check_prevents_reservation():
    s1 = _transfer_states()[1]
    d = fire(cancel(s1).new_state, "fraud.checked")
    assert d.new_state.status == SagaStatus.CANCELLED and not d.emitted("account.reserve_funds")
    assert transitions(d) == ["CANCELLED"]


def test_cancel_while_awaiting_review_cancels_immediately():
    s1 = _transfer_states()[1]
    parked = fire(s1, "fraud.checked", decision="REVIEW").new_state
    d = cancel(parked)
    assert d.accepted and d.new_state.status == SagaStatus.CANCELLED and transitions(d) == ["CANCELLED"]
    assert (d.step_log[0].step, d.step_log[0].status) == ("AWAITING_REVIEW", StepStatus.CANCELLED)
    late = review(d.new_state, "APPROVE")
    assert not late.accepted and late.step_log[0].details["reason"] == "SAGA_TERMINAL"


def test_cancel_during_reservation_releases_funds_then_cancels():
    p = Parties()
    s2 = _transfer_states(p)[2]
    flagged = cancel(s2).new_state
    d1 = fire(flagged, "funds.reserved")
    assert transitions(d1) == ["FUNDS_RESERVED"] and not d1.emitted("ledger.post_entry")
    assert d1.new_state.status == SagaStatus.COMPENSATING
    assert d1.emitted("account.release_funds")[0]["reason"] == "Cancelled by request"
    d2 = fire(d1.new_state, "funds.released")
    assert d2.new_state.status == SagaStatus.CANCELLED and transitions(d2) == ["CANCELLED"]
    assert d2.new_state.failure_code == "CANCELLED"


def test_cancel_after_posting_started_is_rejected_and_saga_completes():
    states = _transfer_states()
    for at in (states[3], states[4]):  # POST_LEDGER, CAPTURE_FUNDS
        d = cancel(at)
        assert not d.accepted and d.new_state == at
        assert (d.step_log[0].step, d.step_log[0].status) == (CANCEL_STEP, StepStatus.REJECTED)
        assert d.step_log[0].details["reason"] == "PAST_POINT_OF_NO_RETURN"
        assert len(d.emitted("saga.state_changed")) == 1  # rejection is visible to reporting
    done = fire(fire(states[3], "ledger.posted").new_state, "funds.captured")
    assert done.new_state.status == SagaStatus.COMPLETED


def test_cancel_after_completion_is_ignored():
    d = cancel(_transfer_states()[5])
    assert d.ignored and d.step_log[0].details["reason"] == "SAGA_TERMINAL"
    assert not d.emitted("saga.state_changed")


def test_duplicate_cancellation_is_ignored():
    flagged = cancel(_transfer_states()[0]).new_state
    d = cancel(flagged)
    assert d.ignored and d.step_log[0].details["reason"] == "DUPLICATE_CANCELLATION"


def test_pending_cancellation_superseded_by_failure():
    flagged = cancel(_transfer_states()[2]).new_state
    d = fire(flagged, "funds.reservation_failed")
    assert d.new_state.status == SagaStatus.FAILED
    assert (CANCEL_STEP, StepStatus.FAILED) in [(e.step, e.status) for e in d.step_log]


def test_cancel_while_compensating_is_rejected():
    s3 = _transfer_states()[3]
    compensating = fire(s3, "ledger.posting_failed").new_state
    d = cancel(compensating)
    assert not d.accepted and d.step_log[0].details["reason"] == "ALREADY_COMPENSATING"


def test_deposit_cancellation_before_and_after_posting():
    p = Parties()
    s0 = start(PaymentType.DEPOSIT, p).new_state
    s1 = fire(s0, "account.validated").new_state
    d = fire(cancel(s1).new_state, "fraud.checked")
    assert d.new_state.status == SagaStatus.CANCELLED and not d.emitted("ledger.post_entry")
    assert transitions(d) == ["CANCELLED"]
    posting = fire(s1, "fraud.checked").new_state
    assert posting.current_step == SagaStep.POST_LEDGER
    assert not cancel(posting).accepted


def test_cancellation_flag_on_stuck_saga_keeps_it_stuck_until_a_reply_arrives():
    s2 = _transfer_states()[2]
    stuck = engine.on_timeout(s2.evolve(attempts=8), max_attempts=8, now=NOW).new_state
    assert stuck.status == SagaStatus.STUCK
    flagged = cancel(stuck)
    assert flagged.accepted and flagged.new_state.status == SagaStatus.STUCK
    assert flagged.new_state.context.cancel_requested
    assert flagged.new_state.context.stuck_from == SagaStatus.RUNNING
    late = fire(flagged.new_state, "funds.reserved")  # the late reply resumes and honours the cancellation
    assert tracked_type(late) == "account.release_funds" and late.new_state.status == SagaStatus.COMPENSATING
