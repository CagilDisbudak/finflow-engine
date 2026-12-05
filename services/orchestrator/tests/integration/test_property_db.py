"""Hypothesis against real PostgreSQL: random failure points, duplicates, redeliveries, lost replies,
cancellations and reversals → every saga ends terminal and consistent with the money movement.

Gerçek PostgreSQL üzerinde Hypothesis: rastgele hata noktaları, tekrarlar, kaybolan yanıtlar, iptaller ve ters
kayıtlar → her saga para hareketiyle tutarlı bir son durumda biter.
"""

from __future__ import annotations

from finflow_common.events.schemas import PaymentStatus, SagaStatus, SagaType
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from tests.conftest import truncate_all
from tests.support.harness import DbSagaHarness
from tests.support.participants import DeliveryPolicy, World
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
def cases(draw: st.DrawFn):
    payment_type = draw(st.sampled_from(PAYMENT_TYPES))
    failure = draw(st.sampled_from([f for f in FAILURES if applicable(payment_type, f)]))
    scenario = Scenario(payment_type, failure, draw(st.one_of(st.none(), st.integers(1, 10))), draw(st.booleans()),
                        draw(st.sampled_from(REVERSAL_FAILURES)))
    policy = DeliveryPolicy(duplicate_rate=draw(st.sampled_from([0.0, 0.5])),
                            redeliver_rate=draw(st.sampled_from([0.0, 0.5])),
                            drop_rate=draw(st.sampled_from([0.0, 0.3])), max_drops=draw(st.integers(0, 3)))
    return scenario, policy, draw(st.integers(0, 10_000))


@settings(max_examples=60, deadline=None,
          suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(case=cases())
def test_db_saga_always_terminal_and_consistent(engine, session_factory, case):
    scenario, policy, seed = case
    truncate_all(engine)
    world = World(seed=seed, policy=policy)
    record = arrange(world, scenario)
    h = DbSagaHarness(session_factory, world, seed=seed)
    h.send(world.payments.requested(record.payment_id))
    if scenario.cancel_after is not None:
        h.after(scenario.cancel_after, lambda: [world.payments.cancellation(record.payment_id)])
    h.run()
    h.assert_no_dead_letters()
    saga = h.saga(record.payment_id)
    check_forward(world, record, SagaStatus(saga.status), scenario)
    assert saga.next_retry_at is None
    assert all(s.finished_at is not None for s in saga.steps), [(s.step, s.status) for s in saga.steps]

    if scenario.reverse and saga.status == SagaStatus.COMPLETED.value:
        failure = scenario.reversal_failure
        if record.payment_type == "WITHDRAWAL" and failure == "reserve":
            failure = None
        arrange_reversal_failure(world, record, failure)
        h.send(world.payments.reversal(record.payment_id))
        h.run()
        h.assert_no_dead_letters()
        rev = h.saga(record.payment_id, SagaType.REVERSAL)
        world.assert_money_consistent()
        assert rev.status == ("COMPLETED" if failure is None else "FAILED")
        world.assert_payment_outcome(record, PaymentStatus.REVERSED if failure is None else PaymentStatus.COMPLETED)
