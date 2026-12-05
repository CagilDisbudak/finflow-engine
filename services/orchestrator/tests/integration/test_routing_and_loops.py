"""Saga lookup fallbacks and recovery-loop robustness. / Saga bulma yedekleri ve kurtarma döngüsü dayanıklılığı."""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime

import pytest
from finflow_common.events.envelope import new_event
from finflow_common.events.schemas import PaymentType, SagaType
from sqlalchemy import update

from orchestrator_service.models import Saga
from orchestrator_service.services.recovery import RecoveryService
from tests.support.harness import DbSagaHarness
from tests.support.participants import World

pytestmark = pytest.mark.usefixtures("db")


def _strip_saga_id_from_ledger(world: World) -> None:
    original = world.route

    def route(env):
        out = []
        for rep in original(env):
            if rep.event_type.startswith("ledger."):
                rep = rep.model_copy(update={"payload": {**rep.payload, "saga_id": None, "step": None}})
            out.append(rep)
        return out

    world.route = route  # type: ignore[method-assign]


def test_reversal_ledger_reply_without_saga_id_is_routed_by_rev_reference(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.run()
    _strip_saga_id_from_ledger(world)
    h.send(world.payments.reversal(r.payment_id))
    h.run()
    h.assert_no_dead_letters()
    assert h.saga(r.payment_id, SagaType.REVERSAL).status == "COMPLETED"
    world.assert_money_consistent()


def test_ledger_reply_without_any_identifier_is_acknowledged(db):
    world = World()
    h = DbSagaHarness(db, world)
    orphan = new_event("ledger.posted", {
        "entry_id": uuid.uuid4(), "reference": "MANUAL-1", "entry_type": "TRANSFER", "currency": "USD",
        "posted_at": datetime.now(UTC), "lines": []}, producer="ledger-service", key="manual")
    h.send(orphan)
    h.run()
    h.assert_no_dead_letters()


def test_recovery_skips_sagas_without_a_command_and_survives_errors(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.consume(h.inbound.popleft())
    with db.begin() as s:
        s.execute(update(Saga).values(last_command_type=None, last_command_payload=None))
    h.clock.advance(3600)
    assert h.recovery.run_once().skipped == 1

    class Broken:
        def __call__(self):
            raise RuntimeError("database down")

    broken = RecoveryService(h.service, Broken())  # type: ignore[arg-type]
    broken.settings = h.settings.model_copy(update={"gauge_refresh_seconds": 0.0})
    stop = threading.Event()
    t = threading.Thread(target=broken.run_forever, args=(stop, 0.01))
    t.start()
    stop.wait(0.05)
    stop.set()
    t.join(2)
    assert not t.is_alive()


def test_run_forever_refreshes_gauges(db):
    world = World()
    h = DbSagaHarness(db, world)
    h.recovery.settings = h.settings.model_copy(update={"gauge_refresh_seconds": 0.0})
    calls = []
    original = h.recovery.refresh_gauges
    h.recovery.refresh_gauges = lambda: calls.append(original())  # type: ignore[method-assign]
    stop = threading.Event()
    t = threading.Thread(target=h.recovery.run_forever, args=(stop, 0.01))
    t.start()
    while not calls:
        stop.wait(0.01)
    stop.set()
    t.join(2)
    assert calls and not t.is_alive()
