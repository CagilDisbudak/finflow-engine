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


def _create_topics(*names):
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": BOOTSTRAP})
    for f in admin.create_topics([NewTopic(n, 1, 1) for n in names]).values():
        f.result(10)
    time.sleep(1)


def _drain(topic, isolation, until_key, timeout=30, linger=3.0):
    """Read ``topic`` from the start with the given isolation level until ``until_key`` shows up (then keep
    reading for ``linger`` seconds, so duplicates would be seen)."""
    from confluent_kafka import Consumer

    c = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": f"drain-{uuid.uuid4().hex[:8]}",
                  "auto.offset.reset": "earliest", "isolation.level": isolation, "enable.auto.commit": False})
    c.subscribe([topic])
    keys, deadline = [], time.time() + timeout
    try:
        while time.time() < deadline:
            m = c.poll(1.0)
            if m is None or m.error():
                continue
            keys.append(m.key().decode())
            if keys[-1] == until_key:
                deadline = min(deadline, time.time() + linger)
    finally:
        c.close()
    return keys


def test_relay_batch_is_all_or_nothing_for_read_committed_consumers(topics):
    """An oversized message aborts the whole transaction: read_committed consumers never see its batch.
    Aşırı büyük mesaj tüm transaction'ı iptal eder: read_committed tüketici o partiyi hiç görmez."""
    from finflow_common.messaging.errors import PublishError, TransactionAborted
    from finflow_common.messaging.producer import OutgoingMessage

    topic = f"test-txn-{uuid.uuid4().hex[:8]}"
    _create_topics(topic)
    producer = KafkaProducer(BOOTSTRAP, "test-txn-relay", transactional=True)
    try:
        aborted = [OutgoingMessage(topic, f"aborted-{i}", b"{}") for i in range(3)]
        aborted.append(OutgoingMessage(topic, "too-big", b"x" * 2_000_000))
        results = producer.publish_batch(aborted)
        assert all(isinstance(r, TransactionAborted) for r in results[:3])
        assert isinstance(results[3], PublishError) and not isinstance(results[3], TransactionAborted)
        assert producer.publish_batch([OutgoingMessage(topic, f"ok-{i}", b"{}") for i in range(3)]) == [None] * 3
    finally:
        producer.close()
    assert _drain(topic, "read_committed", "ok-2") == ["ok-0", "ok-1", "ok-2"]


def test_dlq_move_and_offset_commit_are_one_transaction(topics):
    """Read-process-write against a real broker: the failing message lands in the DLQ exactly once and the group's
    committed offset moves past it. / Başarısız mesaj DLQ'ya tam bir kez düşer, grup ofseti ilerler."""
    from confluent_kafka import Consumer, TopicPartition

    from finflow_common.messaging.errors import NonRetryableError
    from finflow_common.messaging.producer import OutgoingMessage

    group = f"test-rpw-{uuid.uuid4().hex[:8]}"
    topic = f"test-rpw-src-{uuid.uuid4().hex[:8]}"
    _create_topics(topic, f"retry.{group}", f"dlq.{group}")
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="poison")
    done = threading.Event()

    def handler(e, ctx):
        done.set()
        raise NonRetryableError("cannot process")

    proc = MessageProcessor(service="test", group_id=group, handlers={"customer.registered": handler},
                            producer=KafkaProducer(BOOTSTRAP, "test-rpw", transactional=True))
    runner = KafkaConsumerRunner(bootstrap_servers=BOOTSTRAP, group_id=group, topics=[topic], processor=proc)
    assert runner.atomic_forward
    feeder = KafkaProducer(BOOTSTRAP, "test-rpw-feed", transactional=False)
    feeder.publish_batch([OutgoingMessage(topic, "poison", env.to_bytes())])
    feeder.close()
    t = threading.Thread(target=runner.run, daemon=True)
    t.start()
    assert done.wait(30)
    keys = _drain(f"dlq.{group}", "read_committed", "poison")
    runner.stop_event.set()
    t.join(15)
    assert keys == ["poison"]
    probe = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group, "isolation.level": "read_committed"})
    try:
        [committed] = probe.committed([TopicPartition(topic, 0)], timeout=10)
    finally:
        probe.close()
    assert committed.offset == 1  # the offset was committed by the DLQ transaction


def test_group_lag_returns_to_zero_despite_transaction_markers(topics):
    """Every transaction leaves a commit marker that takes an offset. Committing msg.offset()+1 would leave a lag
    of 1 per partition forever; the runner commits the end offset at partition EOF instead.
    Her transaction ofset harcayan bir işaretçi bırakır; runner bölüm sonunda bitiş ofsetini commit eder."""
    from confluent_kafka import Consumer, TopicPartition

    group = f"test-lag-{uuid.uuid4().hex[:8]}"
    topic = f"test-lag-src-{uuid.uuid4().hex[:8]}"
    _create_topics(topic, f"retry.{group}", f"dlq.{group}")
    producer = KafkaProducer(BOOTSTRAP, "test-lag-feed", transactional=True)
    events = [new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                        producer="identity-service", key=f"k{i}") for i in range(3)]
    for env in events:  # three transactions → data at 0, 2, 4 and markers at 1, 3, 5
        producer.publish_batch([envelope_message(topic, env)])
    producer.close()
    seen = []
    proc = MessageProcessor(service="test", group_id=group,
                            handlers={"customer.registered": lambda e, ctx: seen.append(ctx.offset)},
                            producer=KafkaProducer(BOOTSTRAP, "test-lag", transactional=True))
    runner = KafkaConsumerRunner(bootstrap_servers=BOOTSTRAP, group_id=group, topics=[topic], processor=proc)
    t = threading.Thread(target=runner.run, daemon=True)
    t.start()
    deadline = time.time() + 30
    while len(seen) < 3 and time.time() < deadline:
        time.sleep(0.2)
    time.sleep(2)
    runner.stop_event.set()
    t.join(15)
    assert seen == [0, 2, 4]
    probe = Consumer({"bootstrap.servers": BOOTSTRAP, "group.id": group})
    try:
        [committed] = probe.committed([TopicPartition(topic, 0)], timeout=10)
        _low, high = probe.get_watermark_offsets(TopicPartition(topic, 0), timeout=10)
    finally:
        probe.close()
    assert high == 6 and committed.offset == high  # lag 0


def test_consumer_started_before_its_topic_exists_still_consumes(topics):
    """The kind finding: a worker that starts before Strimzi created its topics must still join and consume.
    kind bulgusu: Strimzi topic'leri oluşturmadan başlayan worker yine de gruba katılıp tüketmeli."""
    from finflow_common.messaging.producer import OutgoingMessage

    group = f"test-late-{uuid.uuid4().hex[:8]}"
    topic = f"test-late-src-{uuid.uuid4().hex[:8]}"
    seen = threading.Event()
    proc = MessageProcessor(service="test", group_id=group,
                            handlers={"customer.registered": lambda e, ctx: seen.set()},
                            producer=KafkaProducer(BOOTSTRAP, "test-late", transactional=True))
    runner = KafkaConsumerRunner(bootstrap_servers=BOOTSTRAP, group_id=group, topics=[topic], processor=proc)
    t = threading.Thread(target=runner.run, daemon=True)
    t.start()
    time.sleep(5)  # the runner waits: neither the topic nor its retry topic exists yet
    _create_topics(topic, f"retry.{group}", f"dlq.{group}")
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="late")
    time.sleep(8)  # subscribe + first rebalance / abonelik + ilk dengeleme
    feeder = KafkaProducer(BOOTSTRAP, "test-late-feed", transactional=False)
    feeder.publish_batch([OutgoingMessage(topic, "late", env.to_bytes())])
    feeder.close()
    try:
        assert seen.wait(40)
    finally:
        runner.stop_event.set()
        t.join(15)
