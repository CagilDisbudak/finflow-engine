"""Failure-injection scenarios shared by the pure and the database-backed property tests.

Saf ve veritabanlı özellik testlerinin paylaştığı hata enjeksiyonu senaryoları.
"""

from __future__ import annotations

from dataclasses import dataclass

from finflow_common.events.schemas import (
    FraudDecision,
    PaymentStatus,
    PaymentType,
    ReviewDecision,
    SagaStatus,
    ledger_reference,
    reversal_operation_id,
    reversal_reference,
)

from tests.support.participants import PaymentRecord, World

PAYMENT_TYPES = [PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND, PaymentType.WITHDRAWAL,
                 PaymentType.DEPOSIT]
FAILURES = [None, "validate", "fraud_reject", "review_approve", "review_reject", "reserve", "post", "settle",
            "insufficient"]
REVERSAL_FAILURES = [None, "reserve", "post"]

#: Saga status → payment status it must leave behind. / Saga durumu → ödemenin son durumu.
EXPECTED_PAYMENT = {SagaStatus.COMPLETED: PaymentStatus.COMPLETED, SagaStatus.FAILED: PaymentStatus.FAILED,
                    SagaStatus.CANCELLED: PaymentStatus.CANCELLED}


@dataclass(frozen=True)
class Scenario:
    payment_type: PaymentType
    failure: str | None = None
    cancel_after: int | None = None
    reverse: bool = False
    reversal_failure: str | None = None


def applicable(payment_type: PaymentType, failure: str | None) -> bool:
    return not (payment_type == PaymentType.DEPOSIT and failure in ("reserve", "insufficient"))


def arrange(world: World, scenario: Scenario) -> PaymentRecord:
    balance = "50.00" if scenario.failure == "insufficient" else "500.00"
    record = world.new_payment(scenario.payment_type, balance=balance)
    pid, op = record.payment_id, str(record.payment_id)
    failure = scenario.failure
    if failure == "validate":
        world.accounts.fail_validation.add(pid)
    elif failure == "fraud_reject":
        world.fraud.decisions[pid] = FraudDecision.REJECT
    elif failure in ("review_approve", "review_reject"):
        world.fraud.decisions[pid] = FraudDecision.REVIEW
        world.review_plan[pid] = ReviewDecision.APPROVE if failure == "review_approve" else ReviewDecision.REJECT
    elif failure == "reserve":
        world.accounts.fail_reserve.add(op)
    elif failure == "post":
        world.ledger.fail_post.add(ledger_reference(pid))
    elif failure == "settle":
        if scenario.payment_type == PaymentType.DEPOSIT:
            world.accounts.fail_credit.add(op)
        else:
            world.accounts.fail_capture.add(op)
    return record


def arrange_reversal_failure(world: World, record: PaymentRecord, failure: str | None) -> None:
    pid = record.payment_id
    if failure == "reserve":
        world.accounts.fail_reserve.add(reversal_operation_id(pid))
    elif failure == "post":
        world.ledger.fail_reversal.add(reversal_reference(pid))


def expected_without_cancellation(failure: str | None) -> SagaStatus:
    return SagaStatus.COMPLETED if failure in (None, "review_approve") else SagaStatus.FAILED


def check_forward(world: World, record: PaymentRecord, saga_status: SagaStatus, scenario: Scenario) -> None:
    """Terminal + consistent with the money movement. / Son durumda ve para hareketiyle tutarlı."""
    assert saga_status in EXPECTED_PAYMENT, f"saga not terminal: {saga_status}"
    if scenario.cancel_after is None:
        assert saga_status == expected_without_cancellation(scenario.failure)
    world.assert_payment_outcome(record, EXPECTED_PAYMENT[saga_status])
    world.assert_money_consistent()
    templates = [t for t, _ in world.notifications.templates_for(record.payment_id)]
    if saga_status == SagaStatus.COMPLETED:
        assert "PAYMENT_COMPLETED" in templates
    if saga_status == SagaStatus.FAILED:
        assert "PAYMENT_FAILED" in templates
