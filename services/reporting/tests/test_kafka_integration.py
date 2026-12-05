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


def test_consumer_runner_logs_message_from_real_broker(kafka_topic):
    group = f"reporting-it-{uuid.uuid4().hex[:8]}"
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
