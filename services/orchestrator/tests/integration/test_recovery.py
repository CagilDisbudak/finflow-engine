"""Recovery loop on real PostgreSQL: re-sends with new event ids, STUCK, SKIP LOCKED, restarts.

Gerçek PostgreSQL üzerinde kurtarma döngüsü: yeni event_id ile yeniden gönderim, STUCK, SKIP LOCKED.
"""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest
from finflow_common.events.schemas import PaymentType
from sqlalchemy import select

from orchestrator_service.db import messaging
from orchestrator_service.models import Saga, SagaStepRecord
from orchestrator_service.services.recovery import RecoveryService
from orchestrator_service.services.saga_service import SagaService
from tests.support.harness import DbSagaHarness, FakeClock, test_settings
from tests.support.participants import World

pytestmark = pytest.mark.usefixtures("db")


def _started(db, world=None, **settings):
    world = world or World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world, settings=test_settings(**settings) if settings else None)
    h.send(world.payments.requested(r.payment_id))
    h.consume(h.inbound.popleft())  # saga waits for account.validated
    for env in h.publish_outbox():
        world.route(env)  # commands are delivered, but their replies are lost / yanıtlar kaybolur
    return h, r


def _outbox(db, event_type):
    with db() as s:
        return s.scalars(select(messaging.OutboxMessage).where(messaging.OutboxMessage.event_type == event_type)
                         .order_by(messaging.OutboxMessage.id)).all()


def test_expired_saga_resends_identical_payload_with_new_event_id(db):
    h, r = _started(db)
    saga = h.saga(r.payment_id)
    first_due, first_cmd = saga.next_retry_at, saga.last_command_id
    assert first_due == h.clock.now + timedelta(seconds=15) or first_due > h.clock.now
    assert h.recovery.run_once().resent == 0  # not due yet
    h.clock.now = first_due + timedelta(seconds=1)
    result = h.recovery.run_once()
    assert (result.resent, result.stuck) == (1, 0)
    sends = _outbox(db, "account.validate_payment")
    assert len(sends) == 2
    assert sends[0].event_id != sends[1].event_id
    assert sends[0].payload["payload"] == sends[1].payload["payload"]  # identical payload
    after = h.saga(r.payment_id)
    assert after.attempts == 1 and after.last_command_id == sends[1].event_id != first_cmd
    assert after.next_retry_at >= h.clock.now + timedelta(seconds=30)  # 15 · 2^1
    assert after.next_retry_at <= h.clock.now + timedelta(seconds=33)  # + ≤10 % jitter
    retried = [s for s in after.steps if s.status == "RETRIED"]
    assert len(retried) == 1 and retried[0].command_id == sends[1].event_id
    assert any(e.event_type == "saga.state_changed" and e.payload["step_status"] == "RETRIED"
               for e in h.publish_outbox())


def test_backoff_is_capped_and_saga_becomes_stuck_after_max_attempts(db):
    h, r = _started(db, saga_max_attempts=3)
    delays = []
    for _ in range(3):
        due = h.saga(r.payment_id).next_retry_at
        h.clock.now = due + timedelta(seconds=1)
        assert h.recovery.run_once().resent == 1
        delays.append((h.saga(r.payment_id).next_retry_at - h.clock.now).total_seconds())
    assert [round(d // 15) * 15 for d in delays] == [30, 60, 120]
    h.clock.now = h.saga(r.payment_id).next_retry_at + timedelta(seconds=1)
    result = h.recovery.run_once()
    assert result.stuck == 1
    saga = h.saga(r.payment_id)
    assert saga.status == "STUCK" and saga.next_retry_at is None and saga.failure_code == "MAX_ATTEMPTS_EXCEEDED"
    assert saga.steps[-1].status == "STUCK"
    events = [e for e in h.publish_outbox() if e.event_type == "saga.state_changed"]
    assert events[-1].payload["status"] == "STUCK"
    assert not [e for e in h.world.published if e.event_type == "payment.transition_status"
                and e.payload["to_status"] == "FAILED"]  # timeout never fails the payment
    h.clock.advance(10_000)
    assert h.recovery.run_once().resent == 0  # STUCK sagas are not retried automatically


def test_resend_eventually_completes_the_saga_after_restart(db):
    h, r = _started(db)
    # simulate a restart: brand-new service + recovery objects reading the persisted state
    clock = FakeClock(h.clock.now + timedelta(seconds=20))
    service = SagaService(test_settings(), clock=clock)
    RecoveryService(service, db, clock=clock).run_once()
    h.clock.now = clock.now
    h.run()
    assert h.saga(r.payment_id).status == "COMPLETED"
    h.world.assert_money_consistent()


def test_locked_sagas_are_skipped_by_concurrent_recovery_workers(db):
    h, r = _started(db)
    h.clock.now = h.saga(r.payment_id).next_retry_at + timedelta(seconds=1)
    locked = threading.Event()
    release = threading.Event()

    def hold_lock():
        with db.begin() as s:
            s.scalars(select(Saga).with_for_update()).all()
            locked.set()
            release.wait(5)

    t = threading.Thread(target=hold_lock)
    t.start()
    locked.wait(5)
    try:
        result = h.recovery.run_once()
        assert (result.resent, result.skipped) == (0, 1)
    finally:
        release.set()
        t.join()
    assert h.recovery.run_once().resent == 1


def test_parallel_recovery_runs_never_double_send(db):
    world = World()
    harnesses = [_started(db, world)[0] for _ in range(5)]
    clock = harnesses[0].clock
    clock.advance(1000)
    service = SagaService(test_settings(), clock=clock)
    workers = [RecoveryService(service, db, clock=clock) for _ in range(4)]
    results = []
    threads = [threading.Thread(target=lambda w=w: results.append(w.run_once())) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sum(x.resent for x in results) == 5
    assert len(_outbox(db, "account.validate_payment")) == 10


def test_retry_rows_and_gauges(db):
    h, _ = _started(db)
    counts = h.recovery.refresh_gauges()
    assert counts == {"RUNNING": 1}
    with db() as s:
        assert s.scalars(select(SagaStepRecord)).first().command_id is not None


def test_run_forever_stops_on_event(db):
    h, _ = _started(db)
    stop = threading.Event()
    t = threading.Thread(target=h.recovery.run_forever, args=(stop, 0.01))
    t.start()
    stop.set()
    t.join(2)
    assert not t.is_alive()
