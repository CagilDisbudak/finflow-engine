"""Projections from realistic envelopes: idempotency and out-of-order tolerance.

Gerçekçi zarflardan projeksiyonlar: idempotentlik ve sırasız teslim toleransı.
"""

from __future__ import annotations

import random
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from finflow_common.outbox.django_app.models import ProcessedEvent

from events.models import EventLog
from projections.models import AccountDirectory, FraudFact, LedgerLineFact, PaymentFact, SagaFact
from tests.factories import (
    T0,
    account_created,
    account_status_changed,
    at,
    deliver,
    fraud_checked,
    fraud_reviewed,
    ledger_posted,
    payment_lifecycle,
    payment_requested,
    payment_status,
    saga_state,
)

pytestmark = pytest.mark.django_db


def ids(n: int) -> list[uuid.UUID]:
    return [uuid.uuid4() for _ in range(n)]


# --------------------------------------------------------------------------------------------------
# account_directory
# --------------------------------------------------------------------------------------------------
def test_account_created_populates_directory():
    account, customer = ids(2)
    deliver(account_created(account, customer, currency="EUR", account_type="WALLET"))
    row = AccountDirectory.objects.get(pk=account)
    assert (row.customer_id, row.currency, row.account_type, row.status) == (customer, "EUR", "WALLET", "ACTIVE")
    assert row.account_number_last4 == "3456"


def test_account_status_changed_after_created():
    account, customer = ids(2)
    deliver(account_created(account, customer))
    deliver(account_status_changed(account, customer, "ACTIVE", "FROZEN", changed_at=at(60)))
    assert AccountDirectory.objects.get(pk=account).status == "FROZEN"


def test_account_status_changed_before_created_keeps_newer_status():
    account, customer = ids(2)
    deliver(account_status_changed(account, customer, "ACTIVE", "FROZEN", changed_at=at(60)))
    deliver(account_created(account, customer, created_at=at(0)))
    row = AccountDirectory.objects.get(pk=account)
    assert row.status == "FROZEN"
    assert row.currency == "USD" and row.created_at == at(0)


def test_older_status_change_is_ignored():
    account, customer = ids(2)
    deliver(account_created(account, customer, created_at=at(0)))
    deliver(account_status_changed(account, customer, "FROZEN", "ACTIVE", changed_at=at(120)))
    deliver(account_status_changed(account, customer, "ACTIVE", "FROZEN", changed_at=at(60)))
    assert AccountDirectory.objects.get(pk=account).status == "ACTIVE"


def test_late_account_created_backfills_customer_ids():
    src, dst, alice, bob, pid = ids(5)
    deliver(payment_requested(pid, initiator=alice, src=src, dst=dst))
    deliver(ledger_posted(pid, [{"account_ref": src, "direction": "DEBIT", "amount": "100.00"},
                                {"account_ref": dst, "direction": "CREDIT", "amount": "100.00"}]))
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.source_customer_id is None and fact.destination_customer_id is None
    deliver(account_created(src, alice))
    deliver(account_created(dst, bob))
    fact.refresh_from_db()
    assert (fact.source_customer_id, fact.destination_customer_id) == (alice, bob)
    assert set(LedgerLineFact.objects.filter(payment_id=pid).values_list("customer_id", flat=True)) == {alice, bob}


# --------------------------------------------------------------------------------------------------
# payment_facts
# --------------------------------------------------------------------------------------------------
def test_payment_happy_path_projection():
    src, dst, alice, bob, pid = ids(5)
    deliver(account_created(src, alice))
    deliver(account_created(dst, bob))
    for env in payment_lifecycle(pid, initiator=alice, src=src, dst=dst, amount="200.00", step_seconds=0.25):
        deliver(env)
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == "COMPLETED"
    assert fact.amount == Decimal("200.00") and fact.currency == "USD"
    assert fact.payment_type == "TRANSFER" and fact.description == "Rent"
    assert fact.initiator_id == alice
    assert (fact.source_customer_id, fact.destination_customer_id) == (alice, bob)
    assert fact.created_at == T0
    assert fact.completed_at == T0 + timedelta(seconds=1.25)
    assert fact.processing_latency_ms == 1250
    assert fact.ledger_reference == f"PAY-{pid}"
    assert fact.requested_seen is True


def test_status_before_requested_and_out_of_order_statuses():
    src, dst, alice, pid = ids(4)
    events = payment_lifecycle(pid, initiator=alice, src=src, dst=dst, step_seconds=1)
    requested, statuses = events[0], events[1:]
    # COMPLETED first, then the older ones, payment.requested last.
    for env in reversed(statuses):
        deliver(env)
    deliver(requested)
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == "COMPLETED"
    assert fact.description == "Rent"
    assert fact.processing_latency_ms == 5000


def test_failed_payment_records_reason():
    src, alice, pid = ids(3)
    for env in payment_lifecycle(pid, initiator=alice, src=src, dst=None, payment_type="WITHDRAWAL",
                                 final="FAILED", reason_code="INSUFFICIENT_FUNDS"):
        deliver(env)
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == "FAILED"
    assert fact.failure_code == "INSUFFICIENT_FUNDS"
    assert fact.failure_reason == "Insufficient available balance"
    assert fact.failed_at is not None and fact.processing_latency_ms == 400


def test_reversal_failed_returns_to_completed():
    src, dst, alice, pid = ids(4)
    for env in payment_lifecycle(pid, initiator=alice, src=src, dst=dst):
        deliver(env)
    common = {"initiator": alice, "src": src, "dst": dst}
    deliver(payment_status(pid, "COMPLETED", "REVERSING", changed_at=at(60), **common))
    assert PaymentFact.objects.get(pk=pid).status == "REVERSING"
    deliver(payment_status(pid, "REVERSING", "COMPLETED", changed_at=at(70), reason="reversal failed", **common))
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == "COMPLETED"
    assert fact.completed_at == T0 + timedelta(seconds=1.0)  # first completion kept


def test_same_timestamp_tie_broken_by_lifecycle_rank():
    src, alice, pid = ids(3)
    common = {"initiator": alice, "src": src, "dst": None}
    deliver(payment_status(pid, "PROCESSING", "COMPLETED", changed_at=at(5), **common))
    deliver(payment_status(pid, "FUNDS_RESERVED", "PROCESSING", changed_at=at(5), **common))
    assert PaymentFact.objects.get(pk=pid).status == "COMPLETED"


def test_duplicate_delivery_is_applied_once():
    src, dst, alice, pid = ids(4)
    events = payment_lifecycle(pid, initiator=alice, src=src, dst=dst)
    for env in events + events:  # every message redelivered
        deliver(env)
    assert EventLog.objects.filter(key=str(pid)).count() == len(events)
    assert ProcessedEvent.objects.filter(event_id__in=[e.event_id for e in events]).count() == len(events)
    assert PaymentFact.objects.get(pk=pid).status == "COMPLETED"


def test_redelivery_with_new_event_id_is_idempotent():
    src, alice, pid = ids(3)
    env = payment_status(pid, "PROCESSING", "COMPLETED", initiator=alice, src=src, dst=None, changed_at=at(3))
    deliver(env)
    deliver(env.model_copy(update={"event_id": uuid.uuid4()}))  # relay re-publish with a new id
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == "COMPLETED" and fact.completed_at == at(3)
    assert PaymentFact.objects.count() == 1


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(seed=st.integers(min_value=0, max_value=10_000), final=st.sampled_from(["COMPLETED", "FAILED", "CANCELLED"]))
def test_any_delivery_order_converges(seed: int, final: str):
    """Property: whatever the arrival order, the fact converges to the latest status.

    Özellik: varış sırası ne olursa olsun kayıt en son duruma yakınsar.
    """
    src, dst, alice, pid = ids(4)
    events = payment_lifecycle(pid, initiator=alice, src=src, dst=dst, final=final, step_seconds=0.5)
    random.Random(seed).shuffle(events)
    for env in events:
        deliver(env)
    fact = PaymentFact.objects.get(pk=pid)
    assert fact.status == final
    assert fact.amount == Decimal("100.00")
    assert fact.processing_latency_ms is not None


# --------------------------------------------------------------------------------------------------
# ledger_line_facts
# --------------------------------------------------------------------------------------------------
def test_ledger_posted_lines_with_balance_after_and_customer():
    src, dst, alice, bob, pid = ids(5)
    deliver(account_created(dst, bob))
    env = ledger_posted(pid, [
        {"account_ref": src, "direction": "DEBIT", "amount": "50.00", "balance_after": "950.00", "customer_id": alice},
        {"account_ref": dst, "direction": "CREDIT", "amount": "50.00", "balance_after": "50.00"},
    ])
    deliver(env)
    deliver(env)  # duplicate
    lines = list(LedgerLineFact.objects.filter(payment_id=pid).order_by("line_no"))
    assert len(lines) == 2
    assert (lines[0].account_ref, lines[0].direction, lines[0].amount, lines[0].balance_after, lines[0].customer_id) \
        == (str(src), "DEBIT", Decimal("50.00"), Decimal("950.00"), alice)
    assert lines[1].customer_id == bob  # resolved from account_directory
    assert lines[1].reference == f"PAY-{pid}" and lines[1].entry_type == "TRANSFER"


def test_ledger_posted_system_cash_line():
    dst, bob, pid = ids(3)
    deliver(ledger_posted(pid, [{"account_ref": "SYSTEM:CASH:USD", "direction": "DEBIT", "amount": "10.00"},
                                {"account_ref": dst, "direction": "CREDIT", "amount": "10.00", "customer_id": bob}],
                          entry_type="DEPOSIT"))
    cash = LedgerLineFact.objects.get(account_ref="SYSTEM:CASH:USD")
    assert cash.customer_id is None and cash.entry_type == "DEPOSIT"


# --------------------------------------------------------------------------------------------------
# fraud_facts
# --------------------------------------------------------------------------------------------------
def test_fraud_checked_and_reviewed():
    pid, alert = ids(2)
    deliver(fraud_checked(pid, risk_level="HIGH", decision="REVIEW", score=72, alert_id=alert,
                          rules=["LARGE_AMOUNT", "VELOCITY"]))
    fact = FraudFact.objects.get(pk=pid)
    assert (fact.risk_level, fact.decision, fact.risk_score, fact.alert_status) == ("HIGH", "REVIEW", 72, "OPEN")
    assert [h["rule"] for h in fact.rule_hits] == ["LARGE_AMOUNT", "VELOCITY"]
    assert fact.anomaly_score == Decimal("0.610000")
    deliver(fraud_reviewed(pid, alert, decision="REJECT", reviewed_at=at(30)))
    fact.refresh_from_db()
    assert fact.review_decision == "REJECT" and fact.alert_status == "REJECTED"


def test_fraud_reviewed_before_checked():
    pid, alert = ids(2)
    deliver(fraud_reviewed(pid, alert, decision="APPROVE", reviewed_at=at(30)))
    deliver(fraud_checked(pid, risk_level="HIGH", decision="REVIEW", score=70, alert_id=alert))
    fact = FraudFact.objects.get(pk=pid)
    assert fact.alert_status == "APPROVED" and fact.risk_level == "HIGH" and fact.checked_at == T0


@pytest.mark.parametrize(("decision", "alert", "expected"), [
    ("APPROVE", False, None), ("APPROVE", True, "AUTO_APPROVED"), ("REJECT", True, "AUTO_REJECTED"),
    ("REVIEW", True, "OPEN"),
])
def test_alert_status_values(decision, alert, expected):
    pid = uuid.uuid4()
    deliver(fraud_checked(pid, decision=decision, alert_id=uuid.uuid4() if alert else None))
    assert FraudFact.objects.get(pk=pid).alert_status == expected


# --------------------------------------------------------------------------------------------------
# saga_facts
# --------------------------------------------------------------------------------------------------
def test_saga_latest_status_and_out_of_order():
    saga, pid = ids(2)
    deliver(saga_state(saga, pid, "COMPLETED", step="COMPLETE", occurred_at=at(10)))
    deliver(saga_state(saga, pid, "RUNNING", step="VALIDATE_ACCOUNTS", occurred_at=at(0)))
    fact = SagaFact.objects.get(pk=saga)
    assert (fact.status, fact.step) == ("COMPLETED", "COMPLETE")
    assert fact.started_at == at(0) and fact.completed_at == at(10)


def test_saga_stuck_then_retried():
    saga, pid = ids(2)
    deliver(saga_state(saga, pid, "RUNNING", occurred_at=at(0)))
    deliver(saga_state(saga, pid, "STUCK", step="POST_LEDGER", occurred_at=at(100), attempts=8))
    assert SagaFact.objects.get(pk=saga).status == "STUCK"
    deliver(saga_state(saga, pid, "RUNNING", step="POST_LEDGER", occurred_at=at(200), attempts=0))
    fact = SagaFact.objects.get(pk=saga)
    assert fact.status == "RUNNING" and fact.attempts == 0 and fact.completed_at is None
