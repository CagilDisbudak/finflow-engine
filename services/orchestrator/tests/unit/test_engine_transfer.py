"""TRANSFER saga (also WALLET_TRANSFER and REFUND): every success and failure path, pure.

TRANSFER sagası (WALLET_TRANSFER ve REFUND dahil): tüm başarı ve hata yolları, saf testler.
"""

from __future__ import annotations

import pytest
from finflow_common.events.schemas import (
    PaymentType,
    SagaStatus,
    SagaStep,
    ledger_reference,
    reversal_reference,
)

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import StepStatus
from tests.support.builders import NOW, Parties, fire, review, start, tracked_type, transitions

TRANSFER_TYPES = [PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND]


def _to_reserve(payment_type=PaymentType.TRANSFER, parties=None):
    parties = parties or Parties()
    d0 = start(payment_type, parties)
    d1 = fire(d0.new_state, "account.validated", owners=parties)
    d2 = fire(d1.new_state, "fraud.checked")
    return parties, [d0, d1, d2]


def test_start_moves_payment_to_validating_and_sends_validation():
    p = Parties()
    d = start(PaymentType.TRANSFER, p)
    s = d.new_state
    assert (s.status, s.current_step, s.attempts) == (SagaStatus.RUNNING, SagaStep.VALIDATE_ACCOUNTS, 0)
    assert transitions(d) == ["VALIDATING"]
    assert tracked_type(d) == "account.validate_payment"
    cmd = d.emitted("account.validate_payment")[0]
    assert cmd["source_account_id"] == str(p.source) and cmd["destination_account_id"] == str(p.destination)
    assert cmd["amount"] == "200.00" and cmd["step"] == "VALIDATE_ACCOUNTS"
    assert s.last_command is not None and s.last_command.payload == cmd
    assert [(e.step, e.status) for e in d.step_log] == [("VALIDATE_ACCOUNTS", StepStatus.STARTED)]
    changed = d.emitted("saga.state_changed")
    assert len(changed) == 1 and changed[0]["status"] == "RUNNING" and changed[0]["step_status"] == "STARTED"


@pytest.mark.parametrize("payment_type", TRANSFER_TYPES)
def test_happy_path(payment_type):
    p = Parties()
    d0 = start(payment_type, p)
    d1 = fire(d0.new_state, "account.validated", owners=p)
    assert tracked_type(d1) == "fraud.evaluate_payment" and transitions(d1) == ["FRAUD_CHECK"]
    assert d1.new_state.context.destination_customer_id == p.payee

    d2 = fire(d1.new_state, "fraud.checked")
    assert tracked_type(d2) == "account.reserve_funds" and transitions(d2) == []
    reserve = d2.emitted("account.reserve_funds")[0]
    assert reserve["operation_id"] == str(p.payment_id) and reserve["account_id"] == str(p.source)

    d3 = fire(d2.new_state, "funds.reserved")
    assert transitions(d3) == ["FUNDS_RESERVED", "PROCESSING"]
    post = d3.emitted("ledger.post_entry")[0]
    assert post["reference"] == ledger_reference(p.payment_id)
    assert post["entry_type"] == ("REFUND" if payment_type == PaymentType.REFUND else "TRANSFER")
    assert post["lines"] == [
        {"account_ref": str(p.source), "direction": "DEBIT", "amount": "200.00"},
        {"account_ref": str(p.destination), "direction": "CREDIT", "amount": "200.00"},
    ]
    assert d3.new_state.context.reserved

    d4 = fire(d3.new_state, "ledger.posted")
    capture = d4.emitted("account.capture_funds")[0]
    assert capture["operation_id"] == str(p.payment_id) and capture["destination_account_id"] == str(p.destination)
    assert d4.new_state.context.posted and transitions(d4) == []

    d5 = fire(d4.new_state, "funds.captured")
    s = d5.new_state
    assert (s.status, s.current_step) == (SagaStatus.COMPLETED, SagaStep.COMPLETE)
    assert d5.tracked_command is None
    done = d5.emitted("payment.transition_status")[0]
    assert done["to_status"] == "COMPLETED" and done["ledger_reference"] == ledger_reference(p.payment_id)
    notes = {(n["template"], n["customer_id"]) for n in d5.emitted("notification.requested")}
    assert notes == {("PAYMENT_COMPLETED", str(p.initiator)), ("PAYMENT_RECEIVED", str(p.payee))}
    assert transitions(d0, d1, d2, d3, d4, d5) == ["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING",
                                                    "COMPLETED"]
    # Every step change is published as saga.state_changed. / Her adım değişikliği yayımlanır.
    for d in (d0, d1, d2, d3, d4, d5):
        assert len(d.emitted("saga.state_changed")) == len(d.step_log)


def test_received_notification_is_not_duplicated_for_own_accounts():
    p = Parties()
    p.payee = p.initiator
    _, ds = _to_reserve(parties=p)
    d = fire(fire(fire(ds[-1].new_state, "funds.reserved").new_state, "ledger.posted").new_state, "funds.captured")
    assert [n["template"] for n in d.emitted("notification.requested")] == ["PAYMENT_COMPLETED"]


def test_validation_failure_fails_without_compensation():
    d0 = start(PaymentType.TRANSFER)
    d1 = fire(d0.new_state, "account.validation_failed")
    s = d1.new_state
    assert (s.status, s.current_step) == (SagaStatus.FAILED, SagaStep.FAIL)
    assert (s.failure_code, s.failure_reason) == ("ACCOUNT_NOT_ACTIVE", "Destination account is frozen")
    t = d1.emitted("payment.transition_status")[0]
    assert (t["to_status"], t["reason_code"]) == ("FAILED", "ACCOUNT_NOT_ACTIVE")
    assert [n["template"] for n in d1.emitted("notification.requested")] == ["PAYMENT_FAILED"]
    assert d1.tracked_command is None
    assert [(e.step, e.status) for e in d1.step_log] == [("VALIDATE_ACCOUNTS", StepStatus.FAILED),
                                                         ("FAIL", StepStatus.FAILED)]


def test_fraud_reject_fails_with_fraud_rejected():
    _, ds = _to_reserve()
    d = fire(ds[1].new_state, "fraud.checked", decision="REJECT", risk_score=95, risk_level="CRITICAL")
    assert d.new_state.status == SagaStatus.FAILED and d.new_state.failure_code == "FRAUD_REJECTED"
    assert "95" not in (d.new_state.failure_reason or "")  # score stays staff-only
    assert transitions(d) == ["FAILED"]
    fraud_row = d.step_log[0]
    assert fraud_row.details["risk_score"] == 95 and fraud_row.status is StepStatus.FAILED


def test_fraud_review_parks_without_timeout_then_approve_continues():
    p = Parties()
    d0 = start(PaymentType.TRANSFER, p)
    d1 = fire(d0.new_state, "account.validated", owners=p)
    alert = "8e0c63f4-29c6-4c43-a0f6-1d3b6c3c0a77"
    d2 = fire(d1.new_state, "fraud.checked", decision="REVIEW", risk_score=60, risk_level="MEDIUM", alert_id=alert)
    s = d2.new_state
    assert (s.status, s.current_step, s.last_command) == (SagaStatus.AWAITING_REVIEW, SagaStep.AWAITING_REVIEW, None)
    assert d2.tracked_command is None and transitions(d2) == []
    assert [(n["template"], n["customer_id"]) for n in d2.emitted("notification.requested")] == [
        ("FRAUD_REVIEW", str(p.initiator))]
    assert engine.on_timeout(s, max_attempts=8, now=NOW).accepted is False  # no timeout while parked

    d3 = review(s, "APPROVE")
    assert d3.new_state.status == SagaStatus.RUNNING and tracked_type(d3) == "account.reserve_funds"
    assert [(e.step, e.status) for e in d3.step_log][:1] == [("AWAITING_REVIEW", StepStatus.SUCCEEDED)]


def test_fraud_review_reject_fails():
    _, ds = _to_reserve()
    parked = fire(ds[1].new_state, "fraud.checked", decision="REVIEW").new_state
    d = review(parked, "REJECT")
    assert d.new_state.status == SagaStatus.FAILED and d.new_state.failure_code == "FRAUD_REJECTED"
    assert transitions(d) == ["FAILED"] and d.tracked_command is None


@pytest.mark.parametrize("decision", ["APPROVE", "REJECT"])
def test_review_decision_arriving_before_fraud_checked_is_buffered(decision):
    _, ds = _to_reserve()
    at_fraud = ds[1].new_state
    early = review(at_fraud, decision)
    assert early.accepted and early.tracked_command is None
    assert early.new_state.context.buffered_review == decision
    assert early.step_log[0].status is StepStatus.STARTED
    d = fire(early.new_state, "fraud.checked", decision="REVIEW")
    if decision == "APPROVE":
        assert tracked_type(d) == "account.reserve_funds" and d.new_state.status == SagaStatus.RUNNING
    else:
        assert d.new_state.status == SagaStatus.FAILED
    assert d.new_state.context.buffered_review is None


def test_reservation_failure_fails_without_release():
    _, ds = _to_reserve()
    d = fire(ds[-1].new_state, "funds.reservation_failed")
    s = d.new_state
    assert s.status == SagaStatus.FAILED and s.failure_code == "INSUFFICIENT_FUNDS"
    assert not d.emitted("account.release_funds") and transitions(d) == ["FAILED"]


def test_posting_failure_releases_then_fails():
    p, ds = _to_reserve()
    reserved = fire(ds[-1].new_state, "funds.reserved").new_state
    d1 = fire(reserved, "ledger.posting_failed")
    assert d1.new_state.status == SagaStatus.COMPENSATING and d1.new_state.current_step == SagaStep.RELEASE_FUNDS
    release = d1.emitted("account.release_funds")[0]
    assert release["operation_id"] == str(p.payment_id)
    assert transitions(d1) == [] and not d1.emitted("ledger.post_reversal")
    d2 = fire(d1.new_state, "funds.released")
    s = d2.new_state
    assert s.status == SagaStatus.FAILED and s.context.released
    t = d2.emitted("payment.transition_status")[0]
    assert (t["to_status"], t["reason_code"]) == ("FAILED", "LEDGER_REJECTED")
    assert (d2.step_log[0].step, d2.step_log[0].status) == ("RELEASE_FUNDS", StepStatus.COMPENSATED)


def test_capture_failure_reverses_ledger_then_releases_then_fails():
    p, ds = _to_reserve()
    posted = fire(fire(ds[-1].new_state, "funds.reserved").new_state, "ledger.posted").new_state
    d1 = fire(posted, "funds.capture_failed")
    assert (d1.new_state.status, d1.new_state.current_step) == (SagaStatus.COMPENSATING, SagaStep.POST_REVERSAL)
    rev = d1.emitted("ledger.post_reversal")[0]
    assert rev["reference"] == reversal_reference(p.payment_id)
    assert rev["original_reference"] == ledger_reference(p.payment_id)
    d2 = fire(d1.new_state, "ledger.posted")
    assert d2.new_state.current_step == SagaStep.RELEASE_FUNDS and d2.new_state.context.compensation_posted
    d3 = fire(d2.new_state, "funds.released")
    assert d3.new_state.status == SagaStatus.FAILED and d3.new_state.failure_code == "CAPTURE_FAILED"
    assert transitions(d1, d2, d3) == ["FAILED"]


def test_failed_compensation_goes_stuck_and_operator_retry_resumes_it():
    _, ds = _to_reserve()
    posted = fire(fire(ds[-1].new_state, "funds.reserved").new_state, "ledger.posted").new_state
    compensating = fire(posted, "funds.capture_failed").new_state
    d = fire(compensating, "ledger.posting_failed")
    s = d.new_state
    assert s.status == SagaStatus.STUCK and s.context.stuck_from == SagaStatus.COMPENSATING
    assert s.context.stuck_reason == "COMPENSATION_FAILED" and s.failure_code == "CAPTURE_FAILED"
    assert d.step_log[-1].status is StepStatus.STUCK and transitions(d) == []
    retried = engine.retry_stuck(s, now=NOW)
    r = retried.new_state
    assert (r.status, r.attempts, r.current_step) == (SagaStatus.COMPENSATING, 0, SagaStep.POST_REVERSAL)
    assert retried.tracked_command.payload == s.last_command.payload
    finished = fire(fire(r, "ledger.posted").new_state, "funds.released")
    assert finished.new_state.status == SagaStatus.FAILED


def test_invalid_request_without_destination_fails_immediately():
    d = start(PaymentType.TRANSFER, destination_account_id=None)
    assert d.new_state.status == SagaStatus.FAILED and d.new_state.failure_code == "INVALID_PAYMENT_REQUEST"
    assert transitions(d) == ["VALIDATING", "FAILED"] and d.tracked_command is None
