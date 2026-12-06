"""Consumer runtime integration: event_log, DLQ, retry topic, invalid payloads, worker plumbing.

Tüketici çalışma zamanı: olay günlüğü, DLQ, retry topic, geçersiz içerik, işçi altyapısı.
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

from finflow_common.events import TOPICS, new_event
from finflow_common.events.catalog import CONSUMER_GROUPS
from finflow_common.messaging.consumer import Outcome
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import OutboxMessage, ProcessedEvent
from finflow_common.outbox.django_app.services import add_to_outbox

from events.consumers import build_processor, subscribed_topics
from events.models import EventLog
from events.services import decode_headers, purge_event_log
from projections.models import PaymentFact
from tests.factories import at, payment_requested, payment_status

pytestmark = pytest.mark.django_db


def test_subscribes_to_every_catalog_topic_and_all_dlqs():
    topics = subscribed_topics()
    assert set(TOPICS) <= set(topics)
    assert {f"dlq.{g}" for g in CONSUMER_GROUPS.values()} <= set(topics)
    assert "account.commands" in topics and "dlq.reporting-service" in topics


def test_processor_logs_event_with_kafka_coordinates():
    producer = InMemoryProducer()
    processor = build_processor(producer)
    pid, alice = uuid.uuid4(), uuid.uuid4()
    env = payment_requested(pid, initiator=alice, src=uuid.uuid4(), dst=uuid.uuid4())
    outcome = processor.process("payment.requested", str(pid), env.to_bytes(), env.kafka_headers(), 3, 42)
    assert outcome == Outcome.PROCESSED
    row = EventLog.objects.get(event_id=env.event_id)
    assert (row.topic, row.partition, row.offset, row.event_type, row.key) == ("payment.requested", 3, 42,
                                                                              "payment.requested", str(pid))
    assert row.producer == "payment-service" and row.correlation_id == env.correlation_id
    assert row.headers["event_type"] == "payment.requested"
    assert row.payload["amount"] == "100.00" and not row.is_dlq
    assert PaymentFact.objects.filter(pk=pid).exists()
    # duplicate delivery → still one row
    processor.process("payment.requested", str(pid), env.to_bytes(), env.kafka_headers(), 3, 42)
    assert EventLog.objects.filter(event_id=env.event_id).count() == 1


def test_commands_and_unknown_event_types_are_logged_without_projection():
    processor = build_processor(InMemoryProducer())
    cmd = new_event("account.release_funds", {"saga_id": uuid.uuid4(), "payment_id": uuid.uuid4(),
                                               "step": "RELEASE_FUNDS", "operation_id": "op-1"},
                    producer="orchestrator-service", key="k1")
    assert processor.process("account.commands", "k1", cmd.to_bytes(), cmd.kafka_headers()) == Outcome.PROCESSED
    unknown = cmd.model_copy(update={"event_type": "experimental.thing", "event_id": uuid.uuid4()})
    assert processor.process("experimental.topic", "k1", unknown.to_bytes(), []) == Outcome.PROCESSED
    assert set(EventLog.objects.values_list("event_type", flat=True)) == {"account.release_funds",
                                                                          "experimental.thing"}
    assert not ProcessedEvent.objects.exists()  # no projection → no inbox claim


def test_retry_topic_message_logged_under_original_topic():
    processor = build_processor(InMemoryProducer())
    pid = uuid.uuid4()
    env = payment_requested(pid, initiator=uuid.uuid4(), src=None, dst=uuid.uuid4(), payment_type="DEPOSIT")
    headers = [("x-original-topic", b"payment.requested"), ("x-attempt", b"2")]
    processor.process("retry.reporting-service", str(pid), env.to_bytes(), headers, 0, 7)
    row = EventLog.objects.get(event_id=env.event_id)
    assert row.topic == "payment.requested" and row.attempt == 2


def test_schema_invalid_payload_goes_to_dlq_and_rolls_back():
    producer = InMemoryProducer()
    processor = build_processor(producer)
    good = payment_status(uuid.uuid4(), None, "CREATED", initiator=uuid.uuid4(), src=None, dst=None,
                          changed_at=at(0))
    data = json.loads(good.to_json())
    data["payload"]["amount"] = 12.5  # float amount → schema violation
    outcome = processor.process("payment.status_changed", good.key, json.dumps(data).encode(), [])
    assert outcome == Outcome.DEAD_LETTERED
    assert [m.topic for m in producer.messages] == ["dlq.reporting-service"]
    assert not EventLog.objects.exists() and not PaymentFact.objects.exists()


def test_dlq_messages_recorded_with_error_headers_never_redead_lettered():
    producer = InMemoryProducer()
    processor = build_processor(producer)
    env = payment_requested(uuid.uuid4(), initiator=uuid.uuid4(), src=uuid.uuid4(), dst=uuid.uuid4())
    headers = [("x-original-topic", b"payment.requested"), ("x-error", b"max retries exceeded: boom"),
               ("x-attempt", b"5"), ("x-consumer-group", b"fraud-service"), ("x-failed-at", b"2026-12-05T12:00:00Z")]
    assert processor.process("dlq.fraud-service", env.key, env.to_bytes(), headers, 1, 9) == Outcome.PROCESSED
    row = EventLog.objects.get(topic="dlq.fraud-service")
    assert row.is_dlq and row.event_id == env.event_id and row.event_type == "payment.requested"
    assert (row.original_topic, row.error, row.attempt, row.consumer_group) == (
        "payment.requested", "max retries exceeded: boom", 5, "fraud-service")
    assert row.headers["x-error"] == "max retries exceeded: boom"
    assert not PaymentFact.objects.exists()  # DLQ copies never touch projections

    # Invalid bytes on our own DLQ: stored raw, no loop (nothing produced). / Döngü yok.
    garbage = b"{not json"
    for _ in range(2):
        processor.process("dlq.reporting-service", None, garbage, [("x-error", b"invalid envelope")], 0, 11)
    raw_rows = EventLog.objects.filter(topic="dlq.reporting-service")
    assert raw_rows.count() == 1
    assert raw_rows[0].raw_value == "{not json" and raw_rows[0].event_type == "unknown"
    assert producer.messages == []


def test_dlq_partial_json_uses_available_fields():
    processor = build_processor(InMemoryProducer())
    eid = uuid.uuid4()
    value = json.dumps({"event_id": str(eid), "event_type": "funds.reserved", "payload": {"x": 1},
                        "occurred_at": "2026-12-05T10:00:00Z", "schema_version": 9}).encode()
    processor.process("dlq.orchestrator-service", "k", value, [], 0, 1)
    row = EventLog.objects.get(event_id=eid)
    assert row.event_type == "funds.reserved" and row.schema_version == 9 and row.payload == {"x": 1}
    assert row.consumer_group == "orchestrator-service" and row.raw_value


def test_decode_headers():
    assert decode_headers([("a", b"1"), ("b", None), ("c", "x")]) == {"a": "1", "c": "x"}


def test_purge_event_log_respects_retention():
    processor = build_processor(InMemoryProducer())
    old = payment_requested(uuid.uuid4(), initiator=uuid.uuid4(), src=None, dst=uuid.uuid4(),
                            requested_at=timezone.now() - timedelta(days=20))
    new = payment_requested(uuid.uuid4(), initiator=uuid.uuid4(), src=None, dst=uuid.uuid4(),
                            requested_at=timezone.now())
    for env in (old, new):
        processor.process("payment.requested", env.key, env.to_bytes(), [])
    ProcessedEvent.objects.filter(event_id=old.event_id).update(processed_at=timezone.now() - timedelta(days=20))
    assert purge_event_log(14, batch_size=1) == 1
    assert list(EventLog.objects.values_list("event_id", flat=True)) == [new.event_id]
    assert not ProcessedEvent.objects.filter(event_id=old.event_id).exists()
    # projections are not purged / projeksiyonlar silinmez
    assert PaymentFact.objects.count() == 2


def test_relay_loop_publishes_outbox(monkeypatch):
    from events.management.commands import run_worker

    producer = InMemoryProducer()
    monkeypatch.setattr(run_worker, "KafkaProducer", lambda *a, **k: producer)
    env = new_event("reconciliation.completed", {"report_id": uuid.uuid4(), "status": "BALANCED",
                                                 "discrepancy_count": 0, "run_at": timezone.now()},
                    producer="reporting-service", key="r1")
    add_to_outbox(env)
    stop = threading.Event()
    original = run_worker.DjangoOutboxRelay.run_once

    def run_once_then_stop(self):
        n = original(self)
        stop.set()
        return n

    monkeypatch.setattr(run_worker.DjangoOutboxRelay, "run_once", run_once_then_stop)
    run_worker.relay_loop(stop, interval=0)
    assert [m.topic for m in producer.messages] == ["reconciliation.completed"]
    assert OutboxMessage.objects.get(event_id=env.event_id).status == "PUBLISHED"


def test_consumer_runner_factory_builds_without_broker():
    from events.management.commands.run_worker import make_consumer_runner

    runner = make_consumer_runner()
    try:
        assert "retry.reporting-service" in runner.topics
        assert "dlq.payment-service" in runner.topics
        assert runner.processor.group_id == "reporting-service"
    finally:
        runner._consumer.close()


def test_batch_transaction_isolates_a_bad_message_and_deduplicates():
    """Batch mode: one outer transaction, one savepoint per event – a schema-invalid event is dead-lettered and
    rolled back alone, a duplicate in the same batch is skipped, the good events are projected.

    Toplu mod: kötü olay tek başına geri alınır, aynı partideki tekrar atlanır, iyi olaylar yansıtılır."""
    from events.management.commands.run_worker import batch_transaction

    producer = InMemoryProducer()
    processor = build_processor(producer)
    a, b = uuid.uuid4(), uuid.uuid4()
    env_a = payment_requested(a, initiator=uuid.uuid4(), src=uuid.uuid4(), dst=uuid.uuid4())
    env_b = payment_requested(b, initiator=uuid.uuid4(), src=uuid.uuid4(), dst=uuid.uuid4())
    bad = json.loads(payment_status(uuid.uuid4(), None, "CREATED", initiator=uuid.uuid4(), src=None, dst=None,
                                    changed_at=at(0)).to_json())
    bad["payload"]["amount"] = 12.5
    with batch_transaction():
        outcomes = [
            processor.process("payment.requested", str(a), env_a.to_bytes(), [], 0, 1),
            processor.process("payment.status_changed", "x", json.dumps(bad).encode(), [], 0, 2),
            processor.process("payment.requested", str(b), env_b.to_bytes(), [], 0, 3),
            processor.process("payment.requested", str(a), env_a.to_bytes(), [], 0, 1),  # redelivery
        ]
    assert outcomes == [Outcome.PROCESSED, Outcome.DEAD_LETTERED, Outcome.PROCESSED, Outcome.PROCESSED]
    assert set(PaymentFact.objects.values_list("pk", flat=True)) == {a, b}
    assert EventLog.objects.filter(event_id=env_a.event_id).count() == 1 and EventLog.objects.count() == 2
    assert [m.topic for m in producer.messages] == ["dlq.reporting-service"]
