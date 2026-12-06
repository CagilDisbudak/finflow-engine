"""Real-broker round trip on a throwaway topic and consumer group (marker ``kafka``).

Geçici bir topic ve tüketici grubu üzerinde gerçek broker testi. Never publishes to shared FinFlow topics,
so other services are not affected. / Paylaşılan FinFlow topic'lerine asla yayın yapmaz.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime

import pytest
from django.conf import settings

from finflow_common.events import new_event
from finflow_common.messaging.consumer import KafkaConsumerRunner
from finflow_common.messaging.producer import InMemoryProducer, KafkaProducer

from events.consumers import ReportingMessageProcessor, _CatchAllHandlers, handle_event
from events.models import EventLog

pytestmark = [pytest.mark.kafka, pytest.mark.django_db]


@pytest.fixture
def kafka_topic():
    try:
        from confluent_kafka.admin import AdminClient, NewTopic

        admin = AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS})
        admin.list_topics(timeout=3)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Kafka not reachable: {exc}")
    name = f"reporting-it.{uuid.uuid4().hex[:10]}"
    admin.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])[name].result(timeout=10)
    yield name
    admin.delete_topics([name])[name].result(timeout=10)


def _retry_topic(group: str) -> None:
    """Workers subscribe to their retry topic too and wait until it exists (as kafka-init / Strimzi provide it).
    Worker'lar retry topic'ine de abone olur ve var olana kadar bekler."""
    from confluent_kafka.admin import AdminClient, NewTopic

    name = f"retry.{group}"
    admin = AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS})  # keep a reference until done
    admin.create_topics([NewTopic(name, num_partitions=1, replication_factor=1)])[name].result(timeout=10)


def test_consumer_runner_logs_message_from_real_broker(kafka_topic):
    group = f"reporting-it-{uuid.uuid4().hex[:8]}"
    _retry_topic(group)
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="it-key")
    producer = KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id="reporting-it")
    producer.publish(kafka_topic, env.key, env.to_bytes(), env.kafka_headers())
    producer.close()

    processor = ReportingMessageProcessor(service="reporting-service", group_id=group,
                                          handlers=_CatchAllHandlers(handle_event), producer=InMemoryProducer())
    runner = KafkaConsumerRunner(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS, group_id=group,
                                 topics=[kafka_topic], processor=processor, poll_timeout=0.5)
    original = processor.process

    def process_and_stop(*args, **kwargs):
        outcome = original(*args, **kwargs)
        runner.stop_event.set()
        return outcome

    processor.process = process_and_stop  # type: ignore[method-assign]
    guard = threading.Timer(45, runner.stop_event.set)
    guard.start()
    try:
        runner.run()  # same thread → same DB transaction as the test
    finally:
        guard.cancel()
        from confluent_kafka.admin import AdminClient

        AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS}).delete_consumer_groups([group])
    row = EventLog.objects.get(event_id=env.event_id)
    assert row.topic == kafka_topic and row.partition == 0 and row.offset == 0
    assert row.event_type == "customer.registered" and row.headers["event_type"] == "customer.registered"


def test_batch_runner_consumes_from_real_broker_and_commits_offsets(kafka_topic):
    """Batch mode against a real broker: 5 events in one DB transaction, then the group's offset reaches the end of
    the partition. Every publish here is its own Kafka transaction, so data and commit markers alternate
    (0, 2, 4, 6, 8 + markers): the committed offset is the end offset (10), i.e. lag 0 – not "5"."""
    from confluent_kafka import Consumer, TopicPartition

    from events.management.commands.run_worker import batch_transaction

    group = f"reporting-it-batch-{uuid.uuid4().hex[:8]}"
    _retry_topic(group)
    events = [new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                        producer="identity-service", key=f"k{i}") for i in range(5)]
    producer = KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id="reporting-it-batch")
    for env in events:
        producer.publish(kafka_topic, env.key, env.to_bytes(), env.kafka_headers())
    producer.close()

    processor = ReportingMessageProcessor(service="reporting-service", group_id=group,
                                          handlers=_CatchAllHandlers(handle_event), producer=InMemoryProducer())
    runner = KafkaConsumerRunner(bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS, group_id=group,
                                 topics=[kafka_topic], processor=processor, poll_timeout=0.5,
                                 batch_size=50, batch_transaction=batch_transaction)
    original, done = processor.process, []

    def process_and_count(*args, **kwargs):
        outcome = original(*args, **kwargs)
        done.append(outcome)
        if len(done) == len(events):  # keep polling briefly: the end-of-partition event commits past the marker
            threading.Timer(2.0, runner.stop_event.set).start()
        return outcome

    processor.process = process_and_count  # type: ignore[method-assign]
    guard = threading.Timer(45, runner.stop_event.set)
    guard.start()
    try:
        runner.run()
    finally:
        guard.cancel()
    assert EventLog.objects.filter(event_id__in=[e.event_id for e in events]).count() == 5
    probe = Consumer({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS, "group.id": group})
    try:
        [committed] = probe.committed([TopicPartition(kafka_topic, 0)], timeout=10)
        _low, high = probe.get_watermark_offsets(TopicPartition(kafka_topic, 0), timeout=10)
        offsets = sorted(EventLog.objects.filter(event_id__in=[e.event_id for e in events])
                         .values_list("offset", flat=True))
        assert offsets == [0, 2, 4, 6, 8]  # one commit marker after each transactional publish
        assert committed.offset == high == 10
    finally:
        probe.close()
        from confluent_kafka.admin import AdminClient

        AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS}).delete_consumer_groups([group])
