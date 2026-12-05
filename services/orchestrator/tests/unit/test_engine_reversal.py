"""REVERSAL saga for each original payment type, pure. / Her ödeme tipi için REVERSAL sagası, saf testler."""

from __future__ import annotations

import pytest
from finflow_common.events.schemas import (
    PaymentType,
    SagaStatus,
    SagaStep,
    ledger_reference,
    reversal_operation_id,
    reversal_reference,
)

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import StepStatus
from tests.support.builders import NOW, Parties, cancel, fire, start_reversal, tracked_type, transitions


@pytest.mark.parametrize("payment_type", [PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND])
def test_reversal_of_transfer_reserves_destination_reverses_and_captures_into_source(payment_type):
    p = Parties()
    d0 = start_reversal(payment_type, p, dst_owner=p.payee)
    s0 = d0.new_state
    assert (s0.status, s0.current_step) == (SagaStatus.RUNNING, SagaStep.RESERVE_FUNDS)
    assert transitions(d0) == ["REVERSING"]
    reserve = d0.emitted("account.reserve_funds")[0]
    assert reserve["account_id"] == str(p.destination)
    assert reserve["operation_id"] == reversal_operation_id(p.payment_id)
    d1 = fire(s0, "funds.reserved")
    rev = d1.emitted("ledger.post_reversal")[0]
    assert rev["reference"] == reversal_reference(p.payment_id)
    assert rev["original_reference"] == ledger_reference(p.payment_id) and rev["reason"] == "chargeback"
    d2 = fire(d1.new_state, "ledger.posted")
    capture = d2.emitted("account.capture_funds")[0]
    assert capture["destination_account_id"] == str(p.source)
    assert capture["operation_id"] == reversal_operation_id(p.payment_id)
    d3 = fire(d2.new_state, "funds.captured")
    assert d3.new_state.status == SagaStatus.COMPLETED
    assert transitions(d0, d1, d2, d3) == ["REVERSING", "REVERSED"]
    notes = {(n["template"], n["customer_id"]) for n in d3.emitted("notification.requested")}
    assert notes == {("PAYMENT_REVERSED", str(p.initiator)), ("PAYMENT_REVERSED", str(p.payee))}


def test_reversal_of_withdrawal_posts_reversal_then_credits_source():
    p = Parties()
    d0 = start_reversal(PaymentType.WITHDRAWAL, p)
    assert d0.new_state.current_step == SagaStep.POST_REVERSAL and transitions(d0) == ["REVERSING"]
    assert not d0.emitted("account.reserve_funds")
    d1 = fire(d0.new_state, "ledger.posted")
    credit = d1.emitted("account.credit_funds")[0]
    assert credit["account_id"] == str(p.source) and credit["operation_id"] == reversal_operation_id(p.payment_id)
    d2 = fire(d1.new_state, "funds.credited")
    assert d2.new_state.status == SagaStatus.COMPLETED and transitions(d2) == ["REVERSED"]


def test_reversal_of_deposit_reserves_destination_and_captures_to_cash():
    p = Parties()
    d0 = start_reversal(PaymentType.DEPOSIT, p)
    assert d0.emitted("account.reserve_funds")[0]["account_id"] == str(p.destination)
    d1 = fire(d0.new_state, "funds.reserved")
    d2 = fire(d1.new_state, "ledger.posted")
    assert d2.emitted("account.capture_funds")[0]["destination_account_id"] is None
    d3 = fire(d2.new_state, "funds.captured")
    assert d3.new_state.status == SagaStatus.COMPLETED and transitions(d3) == ["REVERSED"]


def test_reversal_reservation_failure_returns_payment_to_completed():
    p = Parties()
    d0 = start_reversal(PaymentType.TRANSFER, p)
    d1 = fire(d0.new_state, "funds.reservation_failed")
    assert d1.new_state.status == SagaStatus.FAILED
    t = d1.emitted("payment.transition_status")[0]
    assert t["to_status"] == "COMPLETED" and t["reason_code"] == "REVERSAL_FAILED"
    assert t["reason"].startswith("INSUFFICIENT_FUNDS") and t["ledger_reference"] == ledger_reference(p.payment_id)
    assert not d1.emitted("notification.requested")


def test_reversal_posting_failure_releases_destination_hold_then_completed():
    p = Parties()
    reserved = fire(start_reversal(PaymentType.TRANSFER, p).new_state, "funds.reserved").new_state
    d1 = fire(reserved, "ledger.posting_failed")
    assert d1.new_state.status == SagaStatus.COMPENSATING
    assert d1.emitted("account.release_funds")[0]["operation_id"] == reversal_operation_id(p.payment_id)
    d2 = fire(d1.new_state, "funds.released")
    assert d2.new_state.status == SagaStatus.FAILED
    assert [t["to_status"] for t in d2.emitted("payment.transition_status")] == ["COMPLETED"]


def test_withdrawal_reversal_posting_failure_fails_without_release():
    d0 = start_reversal(PaymentType.WITHDRAWAL)
    d1 = fire(d0.new_state, "ledger.posting_failed")
    assert d1.new_state.status == SagaStatus.FAILED and not d1.emitted("account.release_funds")
    assert transitions(d1) == ["COMPLETED"]


@pytest.mark.parametrize(("payment_type", "failure"), [(PaymentType.TRANSFER, "funds.capture_failed"),
                                                       (PaymentType.DEPOSIT, "funds.capture_failed"),
                                                       (PaymentType.WITHDRAWAL, "funds.credit_failed")])
def test_settlement_failure_after_reversal_posted_is_stuck_then_retry_completes(payment_type, failure):
    d = start_reversal(payment_type)
    state = d.new_state
    if payment_type != PaymentType.WITHDRAWAL:
        state = fire(state, "funds.reserved").new_state
    posted = fire(state, "ledger.posted").new_state
    stuck = fire(posted, failure)
    s = stuck.new_state
    assert s.status == SagaStatus.STUCK and s.context.stuck_reason == "REVERSAL_SETTLEMENT_FAILED"
    assert transitions(stuck) == [] and not stuck.emitted("account.release_funds")
    assert stuck.step_log[-1].status is StepStatus.STUCK
    resumed = engine.retry_stuck(s, now=NOW)
    assert resumed.new_state.status == SagaStatus.RUNNING and resumed.new_state.failure_code is None
    ok = "funds.credited" if payment_type == PaymentType.WITHDRAWAL else "funds.captured"
    done = fire(resumed.new_state, ok)
    assert done.new_state.status == SagaStatus.COMPLETED and transitions(done) == ["REVERSED"]


def test_reversal_with_missing_accounts_fails_immediately():
    d = start_reversal(PaymentType.TRANSFER, destination_account_id=None)
    assert d.new_state.status == SagaStatus.FAILED and d.new_state.failure_code == "INVALID_REVERSAL_REQUEST"
    assert transitions(d) == ["COMPLETED"] and tracked_type(d) is None


def test_reversal_cannot_be_cancelled():
    d = cancel(start_reversal(PaymentType.TRANSFER).new_state)
    assert not d.accepted and d.step_log[0].details["reason"] == "NOT_APPLICABLE"
