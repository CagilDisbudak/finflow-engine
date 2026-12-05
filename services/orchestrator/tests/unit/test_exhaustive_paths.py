"""Exhaustive pure walk: every saga type × every failure point × every cancellation point.

Kapsamlı saf yürüyüş: her saga tipi × her hata noktası × her iptal noktası.

The simulated participants move real (fake) money, so each run is checked against the money invariants:
posted ⇒ settled or reversed, reserved ⇒ captured or released, and the payment ends in the status that matches
the saga. / Simüle katılımcılar (sahte) para taşır; her çalıştırma para değişmezlerine göre doğrulanır.
"""

from __future__ import annotations

import itertools

import pytest
from finflow_common.events.schemas import PaymentStatus, PaymentType, SagaStatus, SagaType

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import saga_type_for
from tests.support.participants import World
from tests.support.pure_driver import PureSagaDriver
from tests.support.scenarios import (
    FAILURES,
    PAYMENT_TYPES,
    REVERSAL_FAILURES,
    Scenario,
    applicable,
    arrange,
    arrange_reversal_failure,
    check_forward,
)

CANCEL_POINTS = [None, 1, 2, 3, 4, 5, 6, 8]

CASES = [Scenario(pt, f, c) for pt, f, c in itertools.product(PAYMENT_TYPES, FAILURES, CANCEL_POINTS)
         if applicable(pt, f)]


@pytest.mark.parametrize("scenario", CASES, ids=lambda s: f"{s.payment_type}-{s.failure}-cancel{s.cancel_after}")
def test_every_path_terminates_consistently(scenario):
    world = World(seed=1)
    record = arrange(world, scenario)
    driver = PureSagaDriver(world)
    driver.send(world.payments.requested(record.payment_id))
    if scenario.cancel_after is not None:
        driver.inject_after(scenario.cancel_after, world.payments.cancellation(record.payment_id))
    driver.run()
    state = driver.state_of(record.payment_id, saga_type_for(record.payment_type))
    check_forward(world, record, state.status, scenario)
    if state.status == SagaStatus.CANCELLED:
        # Cancelled sagas never touched the ledger. / İptal edilen sagalar deftere dokunmadı.
        assert not world.commands_for(record.payment_id, "ledger.post_entry")


@pytest.mark.parametrize(("payment_type", "failure"), list(itertools.product(PAYMENT_TYPES, REVERSAL_FAILURES)))
def test_every_reversal_path(payment_type, failure):
    world = World(seed=2)
    record = arrange(world, Scenario(payment_type))
    driver = PureSagaDriver(world)
    driver.send(world.payments.requested(record.payment_id))
    driver.run()
    assert world.payments.status[record.payment_id] == PaymentStatus.COMPLETED
    if payment_type == PaymentType.WITHDRAWAL and failure == "reserve":
        failure = None  # withdrawal reversals do not reserve / para çekme ters kaydı rezervasyon yapmaz
    arrange_reversal_failure(world, record, failure)
    driver.send(world.payments.reversal(record.payment_id))
    driver.run()
    rev = driver.state_of(record.payment_id, SagaType.REVERSAL)
    world.assert_money_consistent()
    if failure is None:
        assert rev.status == SagaStatus.COMPLETED
        world.assert_payment_outcome(record, PaymentStatus.REVERSED)
        assert world.reversal_settled(record)
    else:
        assert rev.status == SagaStatus.FAILED
        world.assert_payment_outcome(record, PaymentStatus.COMPLETED)
        assert world.payments.commands_by_payment[record.payment_id][-1].reason_code == "REVERSAL_FAILED"


@pytest.mark.parametrize("payment_type", PAYMENT_TYPES)
def test_reversal_settlement_failure_is_stuck_until_operator_retry(payment_type):
    world = World(seed=3)
    record = arrange(world, Scenario(payment_type))
    driver = PureSagaDriver(world)
    driver.send(world.payments.requested(record.payment_id))
    driver.run()
    op = f"{record.payment_id}:reversal"
    (world.accounts.fail_credit if payment_type == PaymentType.WITHDRAWAL else world.accounts.fail_capture).add(op)
    driver.send(world.payments.reversal(record.payment_id))
    driver.run()
    rev = driver.state_of(record.payment_id, SagaType.REVERSAL)
    assert rev.status == SagaStatus.STUCK and world.payments.status[record.payment_id] == PaymentStatus.REVERSING
    # Operator fixes the cause and retries. / Operatör nedeni düzeltip yeniden dener.
    world.accounts.fail_credit.discard(op)
    world.accounts.fail_capture.discard(op)
    driver._apply(rev.saga_id, engine.retry_stuck(rev, now=driver.now))
    driver.run()
    assert driver.state_of(record.payment_id, SagaType.REVERSAL).status == SagaStatus.COMPLETED
    world.assert_payment_outcome(record, PaymentStatus.REVERSED)
    world.assert_money_consistent()
