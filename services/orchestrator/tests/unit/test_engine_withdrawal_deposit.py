"""WITHDRAWAL and DEPOSIT sagas, pure. / WITHDRAWAL ve DEPOSIT sagaları, saf testler."""

from __future__ import annotations

from finflow_common.events.schemas import (
    PaymentType,
    SagaStatus,
    SagaStep,
    ledger_reference,
    reversal_reference,
    system_cash_ref,
)

from orchestrator_service.domain.model import StepStatus
from tests.support.builders import Parties, fire, review, start, tracked_type, transitions


def _withdrawal_posted(p):
    d0 = start(PaymentType.WITHDRAWAL, p)
    d1 = fire(d0.new_state, "account.validated", owners=p)
    d2 = fire(d1.new_state, "fraud.checked")
    d3 = fire(d2.new_state, "funds.reserved")
    d4 = fire(d3.new_state, "ledger.posted")
    return [d0, d1, d2, d3, d4]


def test_withdrawal_happy_path_moves_money_to_cash():
    p = Parties()
    ds = _withdrawal_posted(p)
    assert ds[0].emitted("account.validate_payment")[0]["destination_account_id"] is None
    post = ds[3].emitted("ledger.post_entry")[0]
    assert post["entry_type"] == "WITHDRAWAL"
    assert post["lines"] == [
        {"account_ref": str(p.source), "direction": "DEBIT", "amount": "200.00"},
        {"account_ref": system_cash_ref("USD"), "direction": "CREDIT", "amount": "200.00"},
    ]
    capture = ds[4].emitted("account.capture_funds")[0]
    assert capture["destination_account_id"] is None and capture["operation_id"] == str(p.payment_id)
    done = fire(ds[4].new_state, "funds.captured")
    assert done.new_state.status == SagaStatus.COMPLETED
    assert transitions(*ds, done) == ["VALIDATING", "FRAUD_CHECK", "FUNDS_RESERVED", "PROCESSING", "COMPLETED"]
    assert [n["template"] for n in done.emitted("notification.requested")] == ["PAYMENT_COMPLETED"]


def test_withdrawal_capture_failure_is_fully_compensated():
    p = Parties()
    ds = _withdrawal_posted(p)
    d1 = fire(ds[-1].new_state, "funds.capture_failed")
    assert d1.emitted("ledger.post_reversal")[0]["reference"] == reversal_reference(p.payment_id)
    d2 = fire(d1.new_state, "ledger.posted")
    assert tracked_type(d2) == "account.release_funds"
    d3 = fire(d2.new_state, "funds.released")
    assert d3.new_state.status == SagaStatus.FAILED and transitions(d1, d2, d3) == ["FAILED"]


def test_withdrawal_reservation_failure():
    p = Parties()
    d0 = start(PaymentType.WITHDRAWAL, p)
    d2 = fire(fire(d0.new_state, "account.validated").new_state, "fraud.checked")
    d3 = fire(d2.new_state, "funds.reservation_failed")
    assert d3.new_state.status == SagaStatus.FAILED and d3.new_state.failure_code == "INSUFFICIENT_FUNDS"


def _deposit_to_post(p):
    d0 = start(PaymentType.DEPOSIT, p)
    d1 = fire(d0.new_state, "account.validated", owners=p)
    d2 = fire(d1.new_state, "fraud.checked")
    return [d0, d1, d2]


def test_deposit_happy_path_posts_then_credits_without_reservation():
    p = Parties()
    ds = _deposit_to_post(p)
    assert ds[0].emitted("account.validate_payment")[0]["source_account_id"] is None
    assert transitions(ds[2]) == ["PROCESSING"]  # FRAUD_CHECK → PROCESSING (deposit only)
    assert not ds[2].emitted("account.reserve_funds")
    post = ds[2].emitted("ledger.post_entry")[0]
    assert post["entry_type"] == "DEPOSIT" and post["reference"] == ledger_reference(p.payment_id)
    assert post["lines"] == [
        {"account_ref": system_cash_ref("USD"), "direction": "DEBIT", "amount": "200.00"},
        {"account_ref": str(p.destination), "direction": "CREDIT", "amount": "200.00"},
    ]
    d3 = fire(ds[2].new_state, "ledger.posted")
    credit = d3.emitted("account.credit_funds")[0]
    assert credit["account_id"] == str(p.destination) and credit["operation_id"] == str(p.payment_id)
    assert d3.new_state.current_step == SagaStep.CREDIT_FUNDS
    d4 = fire(d3.new_state, "funds.credited")
    assert d4.new_state.status == SagaStatus.COMPLETED and d4.new_state.context.settled
    assert transitions(*ds, d3, d4) == ["VALIDATING", "FRAUD_CHECK", "PROCESSING", "COMPLETED"]


def test_deposit_by_staff_notifies_destination_owner():
    p = Parties()
    ds = _deposit_to_post(p)  # payee owns the destination account, initiator is e.g. an operator
    done = fire(fire(ds[2].new_state, "ledger.posted").new_state, "funds.credited")
    notes = {(n["template"], n["customer_id"]) for n in done.emitted("notification.requested")}
    assert notes == {("PAYMENT_COMPLETED", str(p.initiator)), ("PAYMENT_RECEIVED", str(p.payee))}


def test_deposit_posting_failure_fails_directly():
    ds = _deposit_to_post(Parties())
    d = fire(ds[2].new_state, "ledger.posting_failed")
    assert d.new_state.status == SagaStatus.FAILED
    assert not d.emitted("account.release_funds") and not d.emitted("ledger.post_reversal")
    assert transitions(d) == ["FAILED"]


def test_deposit_credit_failure_reverses_ledger_without_release():
    p = Parties()
    ds = _deposit_to_post(p)
    posted = fire(ds[2].new_state, "ledger.posted").new_state
    d1 = fire(posted, "funds.credit_failed")
    assert d1.new_state.status == SagaStatus.COMPENSATING and tracked_type(d1) == "ledger.post_reversal"
    d2 = fire(d1.new_state, "ledger.posted")
    assert d2.new_state.status == SagaStatus.FAILED and not d2.emitted("account.release_funds")
    assert d2.new_state.failure_code == "CREDIT_FAILED"
    assert (d2.step_log[0].step, d2.step_log[0].status) == ("POST_REVERSAL", StepStatus.COMPENSATED)


def test_deposit_fraud_review_approval_resumes_with_processing_and_post():
    ds = _deposit_to_post(Parties())
    parked = fire(ds[1].new_state, "fraud.checked", decision="REVIEW").new_state
    d = review(parked, "APPROVE")
    assert transitions(d) == ["PROCESSING"] and tracked_type(d) == "ledger.post_entry"


def test_deposit_without_destination_fails_immediately():
    d = start(PaymentType.DEPOSIT, destination_account_id=None)
    assert d.new_state.status == SagaStatus.FAILED and d.new_state.failure_reason.endswith("destination_account_id")
