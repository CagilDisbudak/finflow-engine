"""End-to-end sagas against real PostgreSQL with simulated participants (incl. failures and duplicates).

Gerçek PostgreSQL ve simüle katılımcılarla uçtan uca sagalar (hatalar ve tekrarlar dahil).
"""

from __future__ import annotations

import pytest
from finflow_common.events.schemas import (
    FraudDecision,
    PaymentStatus,
    PaymentType,
    ReviewDecision,
    SagaStatus,
    SagaType,
    ledger_reference,
    reversal_reference,
)
from sqlalchemy import func, select

from orchestrator_service.db import messaging
from orchestrator_service.models import Saga, SagaStepRecord
from tests.support.harness import DbSagaHarness
from tests.support.participants import DeliveryPolicy, World

pytestmark = pytest.mark.usefixtures("db")

TRANSITIONS_TRANSFER = [PaymentStatus.CREATED, PaymentStatus.VALIDATING, PaymentStatus.FRAUD_CHECK,
                        PaymentStatus.FUNDS_RESERVED, PaymentStatus.PROCESSING, PaymentStatus.COMPLETED]


def _run(db, world, *records, **kw):
    h = DbSagaHarness(db, world, **kw)
    for r in records:
        h.send(world.payments.requested(r.payment_id))
    h.run()
    h.assert_no_dead_letters()
    return h


@pytest.mark.parametrize("payment_type", [PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND,
                                          PaymentType.WITHDRAWAL, PaymentType.DEPOSIT])
def test_happy_path_completes_with_post_and_settlement(db, payment_type):
    world = World()
    r = world.new_payment(payment_type)
    h = _run(db, world, r)
    saga = h.saga(r.payment_id)
    assert (saga.status, saga.current_step, saga.next_retry_at) == ("COMPLETED", "COMPLETE", None)
    assert saga.completed_at is not None and saga.version > 1
    world.assert_payment_outcome(r, PaymentStatus.COMPLETED)
    world.assert_money_consistent()
    if payment_type == PaymentType.DEPOSIT:
        assert world.payments.history[r.payment_id] == [PaymentStatus.CREATED, PaymentStatus.VALIDATING,
                                                        PaymentStatus.FRAUD_CHECK, PaymentStatus.PROCESSING,
                                                        PaymentStatus.COMPLETED]
    else:
        assert world.payments.history[r.payment_id] == TRANSITIONS_TRANSFER
    last = world.payments.commands_by_payment[r.payment_id][-1]
    assert last.ledger_reference == ledger_reference(r.payment_id)
    steps = [(s.step, s.status) for s in saga.steps]
    assert ("COMPLETE", "SUCCEEDED") in steps and all(s.finished_at is not None for s in saga.steps)
    # every step change published / her adım değişikliği yayımlandı
    published = [e for e in world.saga_events if e.payload["saga_id"] == str(saga.id)]
    assert len(published) >= len(saga.steps)
    with db() as s:
        assert messaging.stats(s)["pending"] == 0


def test_many_concurrent_payments_with_duplicates_all_complete(db):
    world = World(seed=11, policy=DeliveryPolicy(duplicate_rate=0.5, redeliver_rate=0.5))
    records = [world.new_payment(pt) for pt in [PaymentType.TRANSFER, PaymentType.WITHDRAWAL, PaymentType.DEPOSIT,
                                                PaymentType.WALLET_TRANSFER, PaymentType.REFUND] * 3]
    h = DbSagaHarness(db, world)
    for r in records:
        env = world.payments.requested(r.payment_id)
        h.send(env, env)  # duplicate delivery of the request itself (same event id)
    h.run()
    h.assert_no_dead_letters()
    for r in records:
        assert h.saga(r.payment_id).status == "COMPLETED"
        world.assert_payment_outcome(r, PaymentStatus.COMPLETED)
    world.assert_money_consistent()
    with db() as s:
        ignored = s.scalar(select(func.count()).select_from(SagaStepRecord).where(SagaStepRecord.status == "IGNORED"))
        assert ignored > 0  # redelivered replies were recorded as IGNORED
        assert s.scalar(select(func.count()).select_from(Saga)) == len(records)  # INV-9


def test_insufficient_funds_fails_without_money_movement(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER, amount="900.00", balance="100.00")
    h = _run(db, world, r)
    saga = h.saga(r.payment_id)
    assert (saga.status, saga.failure_code) == ("FAILED", "INSUFFICIENT_FUNDS")
    world.assert_payment_outcome(r, PaymentStatus.FAILED)
    world.assert_money_consistent()
    assert ("PAYMENT_FAILED", str(r.initiator_id)) in world.notifications.templates_for(r.payment_id)


def test_ledger_posting_failure_releases_reservation(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    world.ledger.fail_post.add(ledger_reference(r.payment_id))
    h = _run(db, world, r)
    saga = h.saga(r.payment_id)
    assert saga.status == "FAILED" and saga.failure_code == "LEDGER_REJECTED"
    assert world.accounts.reservations[str(r.payment_id)].status == "RELEASED"
    assert world.commands_for(r.payment_id, "account.release_funds")
    world.assert_money_consistent()


@pytest.mark.parametrize("payment_type", [PaymentType.TRANSFER, PaymentType.WITHDRAWAL, PaymentType.DEPOSIT])
def test_settlement_failure_reverses_ledger_and_releases(db, payment_type):
    world = World()
    r = world.new_payment(payment_type)
    target = world.accounts.fail_credit if payment_type == PaymentType.DEPOSIT else world.accounts.fail_capture
    target.add(str(r.payment_id))
    h = _run(db, world, r)
    saga = h.saga(r.payment_id)
    assert saga.status == "FAILED"
    assert reversal_reference(r.payment_id) in world.ledger.entries  # compensating entry posted
    if payment_type != PaymentType.DEPOSIT:
        assert world.accounts.reservations[str(r.payment_id)].status == "RELEASED"
    statuses = [(s.step, s.status) for s in saga.steps]
    assert ("POST_REVERSAL", "COMPENSATED") in statuses
    world.assert_payment_outcome(r, PaymentStatus.FAILED)
    world.assert_money_consistent()


def test_fraud_review_parks_then_analyst_decisions_resume(db):
    world = World()
    approve = world.new_payment(PaymentType.TRANSFER)
    reject = world.new_payment(PaymentType.TRANSFER)
    for r in (approve, reject):
        world.fraud.decisions[r.payment_id] = FraudDecision.REVIEW
    h = _run(db, world, approve, reject)
    assert h.saga(approve.payment_id).status == "AWAITING_REVIEW"
    assert h.saga(approve.payment_id).next_retry_at is None  # no timeout while parked
    assert ("FRAUD_REVIEW", str(approve.initiator_id)) in world.notifications.templates_for(approve.payment_id)
    h.clock.advance(3600)
    h.recovery.run_once()
    assert h.saga(approve.payment_id).attempts == 0
    h.send(world.fraud.review(approve.payment_id, ReviewDecision.APPROVE, with_saga_id=False),
           world.fraud.review(reject.payment_id, ReviewDecision.REJECT))
    h.run()
    assert h.saga(approve.payment_id).status == "COMPLETED"
    assert h.saga(reject.payment_id).status == "FAILED"
    assert h.saga(reject.payment_id).failure_code == "FRAUD_REJECTED"
    world.assert_money_consistent()


def test_cancellation_while_reserving_releases_and_cancels(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    # requested, validated, fraud.checked consumed → saga waits for funds.reserved
    h.after(3, lambda: [world.payments.cancellation(r.payment_id)])
    h.run()
    saga = h.saga(r.payment_id)
    assert saga.status == "CANCELLED"
    assert world.payments.status[r.payment_id] == PaymentStatus.CANCELLED
    assert world.accounts.reservations[str(r.payment_id)].status == "RELEASED"
    assert not world.commands_for(r.payment_id, "ledger.post_entry")
    world.assert_money_consistent()


def test_cancellation_after_posting_is_rejected_and_payment_completes(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.after(4, lambda: [world.payments.cancellation(r.payment_id)])  # after funds.reserved → POST_LEDGER
    h.run()
    saga = h.saga(r.payment_id)
    assert saga.status == "COMPLETED"
    assert ("CANCEL", "REJECTED") in [(s.step, s.status) for s in saga.steps]


@pytest.mark.parametrize("payment_type", [PaymentType.TRANSFER, PaymentType.WITHDRAWAL, PaymentType.DEPOSIT])
def test_reversal_of_completed_payment(db, payment_type):
    world = World()
    r = world.new_payment(payment_type)
    h = _run(db, world, r)
    h.send(world.payments.reversal(r.payment_id))
    h.run()
    rev = h.saga(r.payment_id, SagaType.REVERSAL)
    assert rev.status == "COMPLETED" and rev.customer_id == r.initiator_id
    world.assert_payment_outcome(r, PaymentStatus.REVERSED)
    assert world.reversal_settled(r)
    world.assert_money_consistent()
    assert ("PAYMENT_REVERSED", str(r.initiator_id)) in world.notifications.templates_for(r.payment_id)
    # a second reversal request is idempotent: re-emits the final status / ikinci istek idempotenttir
    h.send(world.payments.reversal(r.payment_id))
    h.run()
    with db() as s:
        assert s.scalar(select(func.count()).select_from(Saga).where(Saga.payment_id == r.payment_id)) == 2
    assert world.payments.commands_by_payment[r.payment_id][-1].to_status == PaymentStatus.REVERSED


def test_failed_reversal_returns_payment_to_completed(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = _run(db, world, r)
    world.accounts.accounts[r.destination_account_id].available -= r.amount  # payee spent the money
    world.accounts.accounts[r.destination_account_id].initial -= r.amount
    h.send(world.payments.reversal(r.payment_id))
    h.run()
    rev = h.saga(r.payment_id, SagaType.REVERSAL)
    assert rev.status == "FAILED" and rev.failure_code == "INSUFFICIENT_FUNDS"
    assert world.payments.status[r.payment_id] == PaymentStatus.COMPLETED
    assert world.payments.commands_by_payment[r.payment_id][-1].reason_code == "REVERSAL_FAILED"
    world.assert_money_consistent()


def test_lost_replies_are_recovered_by_resending_commands(db):
    world = World(seed=5, policy=DeliveryPolicy(drop_rate=1.0, max_drops=3))
    r = world.new_payment(PaymentType.TRANSFER)
    h = _run(db, world, r)
    saga = h.saga(r.payment_id)
    assert saga.status == "COMPLETED"
    retried = [s for s in saga.steps if s.status == "RETRIED"]
    assert len(retried) == 3 and all(s.command_id is not None for s in retried)
    world.assert_money_consistent()


@pytest.mark.parametrize(("payment_type", "outcome"), [(PaymentType.TRANSFER, "COMPLETED"),
                                                       (PaymentType.DEPOSIT, "COMPLETED")])
def test_every_completed_saga_has_post_and_settlement_commands(db, payment_type, outcome):
    world = World()
    r = world.new_payment(payment_type)
    h = _run(db, world, r)
    assert h.saga(r.payment_id).status == outcome
    assert len(world.commands_for(r.payment_id, "ledger.post_entry")) >= 1
    settle = "account.credit_funds" if payment_type == PaymentType.DEPOSIT else "account.capture_funds"
    assert len(world.commands_for(r.payment_id, settle)) >= 1


def test_compensated_sagas_always_end_with_release_or_reversal(db):
    world = World(seed=9, policy=DeliveryPolicy(duplicate_rate=0.4, redeliver_rate=0.4))
    cases = []
    for failure in ("post", "capture", "credit"):
        pt = PaymentType.DEPOSIT if failure == "credit" else PaymentType.TRANSFER
        r = world.new_payment(pt)
        if failure == "post":
            world.ledger.fail_post.add(ledger_reference(r.payment_id))
        elif failure == "capture":
            world.accounts.fail_capture.add(str(r.payment_id))
        else:
            world.accounts.fail_credit.add(str(r.payment_id))
        cases.append((failure, r))
    h = _run(db, world, *(r for _, r in cases))
    for failure, r in cases:
        saga = h.saga(r.payment_id)
        assert saga.status == "FAILED"
        if failure in ("post", "capture"):
            assert world.commands_for(r.payment_id, "account.release_funds")
            assert world.accounts.reservations[str(r.payment_id)].status == "RELEASED"
        if failure in ("capture", "credit"):
            assert world.commands_for(r.payment_id, "ledger.post_reversal")
            assert reversal_reference(r.payment_id) in world.ledger.entries
    world.assert_money_consistent()


def test_unknown_saga_replies_are_acknowledged(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    stray = world.fraud.review(r.payment_id, ReviewDecision.APPROVE)  # no saga for this payment
    h.send(stray)
    h.run()
    h.assert_no_dead_letters()
    assert h.statuses() == {}


def test_saga_rows_store_last_command_for_resend(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.consume(h.inbound.popleft())
    saga = h.saga(r.payment_id)
    assert saga.status == SagaStatus.RUNNING.value and saga.last_command_type == "account.validate_payment"
    assert saga.last_command_payload["payment_id"] == str(r.payment_id)
    assert saga.next_retry_at is not None and saga.correlation_id == f"corr-{r.payment_id}"
    with db() as s:
        row = s.scalars(select(messaging.OutboxMessage)
                        .where(messaging.OutboxMessage.event_id == saga.last_command_id)).one()
        assert row.payload["payload"] == saga.last_command_payload and row.topic == "account.commands"
