"""Hypothesis: random failures, duplicates, redeliveries, lost replies and cancellations (pure engine).

Hypothesis: rastgele hatalar, tekrarlar, yeniden teslimler, kaybolan yanıtlar ve iptaller (saf motor).
Property: the saga always reaches a terminal state consistent with the money movement.
Özellik: saga her zaman para hareketiyle tutarlı bir son duruma ulaşır.
"""

from __future__ import annotations

from finflow_common.events.schemas import PaymentStatus, SagaStatus, SagaType
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from orchestrator_service.domain.model import saga_type_for
from tests.support.participants import DeliveryPolicy, World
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


@st.composite
def scenarios(draw: st.DrawFn) -> tuple[Scenario, DeliveryPolicy, int]:
    payment_type = draw(st.sampled_from(PAYMENT_TYPES))
    failure = draw(st.sampled_from([f for f in FAILURES if applicable(payment_type, f)]))
    cancel_after = draw(st.one_of(st.none(), st.integers(min_value=1, max_value=12)))
    reverse = draw(st.booleans())
    reversal_failure = draw(st.sampled_from(REVERSAL_FAILURES))
    policy = DeliveryPolicy(duplicate_rate=draw(st.sampled_from([0.0, 0.3, 1.0])),
                            redeliver_rate=draw(st.sampled_from([0.0, 0.3, 1.0])),
                            drop_rate=draw(st.sampled_from([0.0, 0.25, 0.5])),
                            max_drops=draw(st.integers(min_value=0, max_value=4)))
    seed = draw(st.integers(min_value=0, max_value=10_000))
    return Scenario(payment_type, failure, cancel_after, reverse, reversal_failure), policy, seed


@settings(max_examples=400, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(scenarios())
def test_saga_always_terminal_and_consistent_with_money(case):
    scenario, policy, seed = case
    world = World(seed=seed, policy=policy)
    record = arrange(world, scenario)
    driver = PureSagaDriver(world)
    driver.send(world.payments.requested(record.payment_id))
    if scenario.cancel_after is not None:
        driver.inject_after(scenario.cancel_after, world.payments.cancellation(record.payment_id))
    driver.run()
    state = driver.state_of(record.payment_id, saga_type_for(record.payment_type))
    check_forward(world, record, state.status, scenario)

    if scenario.reverse and state.status == SagaStatus.COMPLETED:
        failure = scenario.reversal_failure
        if record.payment_type == "WITHDRAWAL" and failure == "reserve":
            failure = None
        arrange_reversal_failure(world, record, failure)
        driver.send(world.payments.reversal(record.payment_id))
        driver.run()
        rev = driver.state_of(record.payment_id, SagaType.REVERSAL)
        world.assert_money_consistent()
        expected = PaymentStatus.REVERSED if failure is None else PaymentStatus.COMPLETED
        assert rev.status == (SagaStatus.COMPLETED if failure is None else SagaStatus.FAILED)
        world.assert_payment_outcome(record, expected)
