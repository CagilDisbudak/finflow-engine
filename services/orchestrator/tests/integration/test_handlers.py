"""Consumer handlers on real PostgreSQL: inbox, row locks, optimistic version, atomicity, errors.

Gerçek PostgreSQL üzerinde tüketici işleyicileri: inbox, satır kilitleri, iyimser sürüm, atomiklik, hatalar.
"""

from __future__ import annotations

import threading
import uuid

import pytest
from finflow_common.chaos import Chaos
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import PaymentType
from finflow_common.messaging.consumer import MessageContext, MessageProcessor, Outcome
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.messaging.producer import InMemoryProducer
from sqlalchemy import func, select

from orchestrator_service.consumers import CONSUMED_EVENT_TYPES, CONSUMED_TOPICS, CONSUMER, build_handlers
from orchestrator_service.db import messaging
from orchestrator_service.models import Saga, SagaStepRecord
from orchestrator_service.services import saga_service as saga_service_module
from orchestrator_service.services.saga_service import SagaService
from tests.support.harness import DbSagaHarness, FakeClock, test_settings
from tests.support.participants import World

pytestmark = pytest.mark.usefixtures("db")
CTX = MessageContext(topic="t", original_topic="t")


class FakeRedis:
    def __init__(self, values):
        self.values = values

    def get(self, key):
        return self.values.get(key)


def _handlers(db, chaos=None):
    service = SagaService(test_settings(), clock=FakeClock())
    return build_handlers(service, db, chaos)


def _count(db, model, *where):
    with db() as s:
        return s.scalar(select(func.count()).select_from(model).where(*where))


def test_consumer_wiring_covers_every_orchestrator_topic():
    assert set(CONSUMED_TOPICS) == {
        "payment.requested", "payment.reversal_requested", "payment.cancellation_requested", "account.validated",
        "account.validation_failed", "funds.reserved", "funds.reservation_failed", "funds.released",
        "funds.captured", "funds.capture_failed", "funds.credited", "funds.credit_failed", "ledger.posted",
        "ledger.posting_failed", "fraud.checked", "fraud.reviewed"}
    assert len(CONSUMED_EVENT_TYPES) == 16


def test_same_event_id_is_applied_once(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    handle = _handlers(db)["payment.requested"]
    env = world.payments.requested(r.payment_id)
    handle(env, CTX)
    handle(env, CTX)
    assert _count(db, Saga) == 1
    assert _count(db, messaging.ProcessedEvent) == 1
    assert _count(db, messaging.OutboxMessage, messaging.OutboxMessage.event_type == "account.validate_payment") == 1


def test_duplicate_request_with_new_event_id_does_not_create_a_second_saga(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    handle = _handlers(db)["payment.requested"]
    handle(world.payments.requested(r.payment_id), CTX)
    handle(world.payments.requested(r.payment_id), CTX)
    assert _count(db, Saga) == 1
    assert _count(db, SagaStepRecord, SagaStepRecord.status == "IGNORED") == 1


def test_concurrent_requests_for_one_payment_create_exactly_one_saga(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    handlers = _handlers(db)
    envs = [world.payments.requested(r.payment_id) for _ in range(8)]
    barrier = threading.Barrier(len(envs))
    errors = []

    def worker(env):
        barrier.wait()
        try:
            handlers["payment.requested"](env, CTX)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(e,)) for e in envs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert _count(db, Saga) == 1  # INV-9
    assert _count(db, messaging.OutboxMessage, messaging.OutboxMessage.event_type == "account.validate_payment") == 1
    assert _count(db, SagaStepRecord, SagaStepRecord.status == "IGNORED") == 7


def test_concurrent_identical_replies_are_serialised_by_the_row_lock(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.consume(h.inbound.popleft())
    [validate_cmd] = [e for e in h.publish_outbox() if e.event_type == "account.validate_payment"]
    [reply] = world.accounts.handle(validate_cmd)
    copies = [reply.model_copy(update={"event_id": uuid.uuid4()}) for _ in range(6)]
    handle = h.processor.handlers["account.validated"]
    barrier = threading.Barrier(len(copies))

    def worker(env):
        barrier.wait()
        handle(env, CTX)

    threads = [threading.Thread(target=worker, args=(e,)) for e in copies]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    saga = h.saga(r.payment_id)
    assert saga.current_step == "FRAUD_CHECK"
    assert _count(db, messaging.OutboxMessage, messaging.OutboxMessage.event_type == "fraud.evaluate_payment") == 1
    assert _count(db, SagaStepRecord, SagaStepRecord.status == "IGNORED") == 5


def test_optimistic_version_increments_on_every_accepted_change(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    h.consume(h.inbound.popleft())
    v1 = h.saga(r.payment_id).version
    h.run()
    assert h.saga(r.payment_id).version > v1


def test_stale_version_update_is_rejected(db):
    from sqlalchemy.orm.exc import StaleDataError

    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    _handlers(db)["payment.requested"](world.payments.requested(r.payment_id), CTX)
    with db() as s1, db() as s2:
        a = s1.scalars(select(Saga)).one()
        b = s2.scalars(select(Saga)).one()
        a.attempts = 1
        s1.commit()
        b.attempts = 2
        with pytest.raises(StaleDataError):
            s2.commit()


def test_failure_inside_the_transaction_rolls_back_saga_inbox_and_outbox(db, monkeypatch):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    handle = _handlers(db)["payment.requested"]

    def boom(*_a, **_k):
        raise RuntimeError("disk full")

    monkeypatch.setattr(saga_service_module.SagaRepository, "write_steps", boom)
    with pytest.raises(RuntimeError):
        handle(world.payments.requested(r.payment_id), CTX)
    assert _count(db, Saga) == 0
    assert _count(db, messaging.ProcessedEvent) == 0
    assert _count(db, messaging.OutboxMessage) == 0


def test_schema_invalid_payload_goes_to_the_dlq(db):
    producer = InMemoryProducer()
    processor = MessageProcessor(service=CONSUMER, group_id=CONSUMER, handlers=_handlers(db), producer=producer)
    bad = EventEnvelope(event_type="funds.reserved", payload={"saga_id": str(uuid.uuid4()), "anything": 1},
                        producer="account-service", key="k", correlation_id="corr-test-1")
    outcome = processor.process("funds.reserved", "k", bad.to_bytes())
    assert outcome == Outcome.DEAD_LETTERED
    assert producer.messages[0].topic == "dlq.orchestrator-service"


def test_invalid_payload_raises_non_retryable(db):
    handle = _handlers(db)["payment.requested"]
    env = EventEnvelope(event_type="payment.requested", payload={"payment_id": str(uuid.uuid4())}, producer="x",
                        key="k", correlation_id="corr-test-2")
    with pytest.raises(NonRetryableError):
        handle(env, CTX)
    assert _count(db, messaging.ProcessedEvent) == 0


def test_chaos_unavailable_makes_consumers_retry(db):
    chaos = Chaos("orchestrator", client=FakeRedis({"chaos:orchestrator:unavailable": "1"}))
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    with pytest.raises(RetryableError):
        _handlers(db, chaos)["payment.requested"](world.payments.requested(r.payment_id), CTX)
    assert _count(db, Saga) == 0


def test_chaos_crash_after_commit_exits_after_the_commit(db, monkeypatch):
    chaos = Chaos("orchestrator", client=FakeRedis({"chaos:orchestrator:crash_after_commit": "1"}))
    exits = []
    monkeypatch.setattr("orchestrator_service.consumers.os._exit", lambda code: exits.append(code))
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    env = world.payments.requested(r.payment_id)
    handle = _handlers(db, chaos)["payment.requested"]
    handle(env, CTX)
    assert exits == [17] and _count(db, Saga) == 1  # committed before the crash
    handle(env, CTX)  # redelivery after restart → inbox dedupe, no second effect
    assert _count(db, Saga) == 1


def test_ledger_reply_without_saga_id_is_routed_by_reference(db):
    world = World()
    r = world.new_payment(PaymentType.TRANSFER)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(r.payment_id))
    # run until the saga waits for ledger.posted, then strip saga_id from the ledger reply
    original_route = world.route

    def route(env):
        replies = original_route(env)
        out = []
        for rep in replies:
            if rep.event_type == "ledger.posted":
                payload = dict(rep.payload)
                payload["saga_id"] = None
                rep = rep.model_copy(update={"payload": payload})
            out.append(rep)
        return out

    world.route = route  # type: ignore[method-assign]
    h.run()
    assert h.saga(r.payment_id).status == "COMPLETED"
