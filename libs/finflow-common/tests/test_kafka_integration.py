"""Real Kafka round trip: ensure topics, publish, consume, retry. / Gerçek Kafka gidiş-dönüş testi."""

import os
import threading
import time
import uuid
from datetime import UTC, datetime

import pytest

from finflow_common.events import new_event
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.errors import RetryableError
from finflow_common.messaging.producer import KafkaProducer, envelope_message

BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:19094")
pytestmark = pytest.mark.kafka


@pytest.fixture(scope="module")
def topics():
    from finflow_common.messaging.topics import ensure_topics

    try:
        ensure_topics(BOOTSTRAP, retries=2)
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"Kafka unavailable: {exc}")


def test_publish_consume_with_one_retry(topics):
    group = f"test-group-{uuid.uuid4().hex[:8]}"
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key=str(uuid.uuid4()))
    attempts: list[int] = []
    done = threading.Event()

    def handler(e, ctx):
        if e.event_id != env.event_id:
            return
        attempts.append(ctx.attempt)
        if ctx.attempt == 0:
            raise RetryableError("first attempt fails")
        done.set()

    producer = KafkaProducer(BOOTSTRAP, "test")
    proc = MessageProcessor(service="test", group_id=group, handlers={"customer.registered": handler},
                            producer=KafkaProducer(BOOTSTRAP, "test-retry"), backoff_base=0.2)
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    futures = admin.create_topics(
        [NewTopic(f"retry.{group}", 1, 1), NewTopic(f"dlq.{group}", 1, 1)])
    for f in futures.values():
        f.result(10)
    time.sleep(2)
    runner = KafkaConsumerRunner(bootstrap_servers=BOOTSTRAP, group_id=group, topics=["customer.registered"],
                                 processor=proc, extra_config={"auto.offset.reset": "latest"})
    t = threading.Thread(target=runner.run, daemon=True)
    t.start()
    time.sleep(6)  # wait for partition assignment
    producer.publish_batch([envelope_message("customer.registered", env)])
    assert done.wait(30), f"attempts seen: {attempts}"
    assert attempts == [0, 1]
    runner.stop_event.set()
    t.join(10)
