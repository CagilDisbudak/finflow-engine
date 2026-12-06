"""Retry topic, backoff and DLQ behaviour. / Retry topic, geri çekilme ve DLQ davranışı."""

import uuid
from datetime import UTC, datetime

from finflow_common.events import new_event
from finflow_common.messaging.consumer import MessageProcessor, Outcome, retry_backoff_seconds
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.messaging.producer import InMemoryProducer, envelope_message


def _env():
    return new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                     producer="identity-service", key="c1")


def _processor(handler, max_retries=3):
    producer = InMemoryProducer()
    return MessageProcessor(service="t", group_id="g", handlers={"customer.registered": handler},
                            producer=producer, max_retries=max_retries), producer


def test_success_and_unknown_type():
    seen = []
    proc, producer = _processor(lambda env, ctx: seen.append(env.event_id))
    m = envelope_message("customer.registered", _env())
    assert proc.process(m.topic, m.key, m.value, m.headers) is Outcome.PROCESSED
    other = envelope_message("account.created", new_event("audit.recorded", {
        "audit_id": uuid.uuid4(), "service": "s", "action": "a", "resource_type": "r",
        "occurred_at": datetime.now(UTC)}, producer="s", key="k"))
    assert proc.process(other.topic, other.key, other.value, other.headers) is Outcome.IGNORED
    assert len(seen) == 1 and producer.messages == []


def test_retry_then_dead_letter_with_attempt_headers():
    def boom(env, ctx):
        raise RetryableError("db down")

    proc, producer = _processor(boom, max_retries=2)
    m = envelope_message("customer.registered", _env())
    assert proc.process(m.topic, m.key, m.value, m.headers) is Outcome.RETRIED
    r1 = producer.messages[-1]
    assert r1.topic == "retry.g" and dict(r1.headers)["x-attempt"] == b"1"
    assert dict(r1.headers)["x-original-topic"] == b"customer.registered"
    assert proc.process(r1.topic, r1.key, r1.value, r1.headers) is Outcome.RETRIED
    r2 = producer.messages[-1]
    assert dict(r2.headers)["x-attempt"] == b"2"
    assert proc.process(r2.topic, r2.key, r2.value, r2.headers) is Outcome.DEAD_LETTERED
    assert producer.messages[-1].topic == "dlq.g"


def test_non_retryable_and_invalid_go_to_dlq():
    def bad(env, ctx):
        raise NonRetryableError("invalid")

    proc, producer = _processor(bad)
    m = envelope_message("customer.registered", _env())
    assert proc.process(m.topic, m.key, m.value, m.headers) is Outcome.DEAD_LETTERED
    assert proc.process("customer.registered", "k", b"not json", []) is Outcome.DEAD_LETTERED
    assert [x.topic for x in producer.messages] == ["dlq.g", "dlq.g"]


def test_backoff_is_exponential():
    assert 1.0 <= retry_backoff_seconds(1) <= 1.1
    assert 8.0 <= retry_backoff_seconds(4) <= 8.8


# ------------------------------------------------------------------------------------------- batch mode
BAD = uuid.uuid4()


def _value(customer_id):
    env = new_event("customer.registered", {"customer_id": customer_id, "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="c1")
    return envelope_message("customer.registered", env).value


class _Msg:
    def __init__(self, topic, partition, offset, value, key="k"):
        self._t, self._p, self._o, self._v, self._k = topic, partition, offset, value, key

    def error(self):
        return None

    def topic(self):
        return self._t

    def partition(self):
        return self._p

    def offset(self):
        return self._o

    def value(self):
        return self._v

    def key(self):
        return self._k.encode()

    def headers(self):
        return []


class _FakeKafka:
    def __init__(self, batches, runner):
        self.batches, self.runner = list(batches), runner
        self.commits, self.seeks = [], []

    def subscribe(self, topics, on_revoke=None):
        pass

    def consume(self, num_messages, timeout):
        if not self.batches:
            self.runner.stop_event.set()
            return []
        return self.batches.pop(0)

    def commit(self, offsets=None, asynchronous=True, message=None):
        if offsets is not None:
            self.commits.append(sorted((tp.topic, tp.partition, tp.offset) for tp in offsets))

    def seek(self, tp):
        self.seeks.append((tp.topic, tp.partition, tp.offset))

    def pause(self, tps):
        pass

    def resume(self, tps):
        pass

    def close(self):
        pass


def _batch_runner(handler, transaction):
    from finflow_common.messaging.consumer import KafkaConsumerRunner

    producer = InMemoryProducer()
    proc = MessageProcessor(service="svc", group_id="svc-group", handlers={"customer.registered": handler},
                            producer=producer)
    runner = KafkaConsumerRunner(bootstrap_servers="localhost:1", group_id="svc-group",
                                 topics=["customer.registered"], processor=proc,
                                 batch_size=50, batch_transaction=transaction)
    return runner, producer


def test_batch_mode_one_transaction_per_batch_and_offsets_after_commit():
    """N messages → one outer transaction → one offset commit per partition (last offset + 1)."""
    import contextlib

    seen, transactions = [], []

    @contextlib.contextmanager
    def tx():
        transactions.append("begin")
        yield
        transactions.append("commit")

    def handler(env, ctx):
        if env.payload["customer_id"] == str(BAD):
            raise RuntimeError("one bad message")
        seen.append(ctx.offset)

    runner, producer = _batch_runner(handler, tx)
    msgs = [_Msg("customer.registered", p, o, _value(BAD if (p, o) == (1, 11) else uuid.uuid4()))
            for p, o in [(0, 5), (1, 10), (0, 6), (1, 11), (1, 12)]]
    runner._consumer = _FakeKafka([msgs], runner)
    runner.run()
    assert transactions == ["begin", "commit"]
    assert sorted(seen) == [5, 6, 10, 12]  # the bad message did not stop the others
    assert [m.topic for m in producer.messages] == ["retry.svc-group"]  # …and went to the retry topic
    expected = [("customer.registered", 0, 7), ("customer.registered", 1, 13)]
    assert runner._consumer.commits == [expected, expected]  # async after the batch + synchronous on shutdown


def test_batch_mode_rolls_back_and_rewinds_when_the_transaction_fails():
    import contextlib

    @contextlib.contextmanager
    def failing_tx():
        yield
        raise RuntimeError("commit failed")  # e.g. the database went away at COMMIT

    runner, _ = _batch_runner(lambda env, ctx: None, failing_tx)
    msgs = [_Msg("customer.registered", p, o, _value(uuid.uuid4())) for p, o in [(0, 5), (1, 10), (0, 6)]]
    runner._consumer = _FakeKafka([msgs], runner)
    import finflow_common.messaging.consumer as consumer_module

    original_sleep = consumer_module.time.sleep
    consumer_module.time.sleep = lambda s: None
    try:
        runner.run()
    finally:
        consumer_module.time.sleep = original_sleep
    assert runner._consumer.commits == []  # nothing acknowledged
    assert sorted(runner._consumer.seeks) == [("customer.registered", 0, 5), ("customer.registered", 1, 10)]


# ---------------------------------------------------------------------------------- read-process-write
class _FakePollKafka(_FakeKafka):
    """Single-message mode: ``poll`` one message at a time. / Tekli mod: her seferinde tek mesaj."""

    def __init__(self, messages, runner):
        super().__init__([], runner)
        self.messages = list(messages)
        self.async_commits = []

    def poll(self, timeout):
        if not self.messages:
            self.runner.stop_event.set()
            return None
        return self.messages.pop(0)

    def commit(self, offsets=None, asynchronous=True, message=None):
        if message is not None:
            self.async_commits.append((message.topic(), message.partition(), message.offset() + 1))
        super().commit(offsets=offsets, asynchronous=asynchronous)

    def consumer_group_metadata(self):
        return "group-metadata"


def _single_runner(handler, producer):
    from finflow_common.messaging.consumer import KafkaConsumerRunner

    proc = MessageProcessor(service="svc", group_id="svc-group", handlers={"customer.registered": handler},
                            producer=producer, max_retries=0)
    return KafkaConsumerRunner(bootstrap_servers="localhost:1", group_id="svc-group",
                               topics=["customer.registered"], processor=proc)


def test_dlq_move_commits_the_offset_in_the_same_transaction():
    """Read-process-write: the DLQ message and the consumed offset are one transaction; the runner does not
    commit that offset again. / DLQ mesajı ve okunan ofset tek transaction; runner ofseti tekrar commit etmez."""

    def handler(env, ctx):
        if env.payload["customer_id"] == str(BAD):
            raise NonRetryableError("permanent")

    producer = InMemoryProducer(transactional=True)
    runner = _single_runner(handler, producer)
    assert runner.atomic_forward
    msgs = [_Msg("customer.registered", 0, o, _value(BAD if o == 6 else uuid.uuid4())) for o in (5, 6, 7)]
    runner._consumer = _FakePollKafka(msgs, runner)
    runner.run()
    assert [m.topic for m in producer.messages] == ["dlq.svc-group"]
    assert [(tp.topic, tp.partition, tp.offset) for tp in producer.committed_offsets] == [
        ("customer.registered", 0, 7)]
    assert runner._consumer.async_commits == [("customer.registered", 0, 6), ("customer.registered", 0, 8)]
    # before the transaction the processed offset was committed synchronously (no offset regression)
    assert runner._consumer.commits[0] == [("customer.registered", 0, 6)]


def test_failed_dlq_transaction_rewinds_and_commits_nothing():
    producer = InMemoryProducer(transactional=True)
    producer.fail = True
    runner = _single_runner(lambda env, ctx: (_ for _ in ()).throw(NonRetryableError("x")), producer)
    runner._consumer = _FakePollKafka([_Msg("customer.registered", 0, 5, _value(uuid.uuid4()))], runner)
    import finflow_common.messaging.consumer as consumer_module

    original_sleep = consumer_module.time.sleep
    consumer_module.time.sleep = lambda s: None
    try:
        runner.run()
    finally:
        consumer_module.time.sleep = original_sleep
    assert producer.committed_offsets == [] and runner._consumer.async_commits == []
    assert runner._consumer.seeks == [("customer.registered", 0, 5)]  # re-processed later


def test_batch_mode_never_commits_offsets_inside_a_forward_transaction():
    """A batch's offsets may only move after its DB transaction, so batch mode forwards without offsets."""
    import contextlib

    runner, _ = _batch_runner(lambda env, ctx: None, contextlib.nullcontext)
    runner.processor.producer = InMemoryProducer(transactional=True)
    from finflow_common.messaging.consumer import KafkaConsumerRunner

    batch = KafkaConsumerRunner(bootstrap_servers="localhost:1", group_id="svc-group", topics=["customer.registered"],
                                processor=runner.processor, batch_size=50, batch_transaction=contextlib.nullcontext)
    assert not batch.atomic_forward


# ------------------------------------------------------------------------------- end-of-partition commits
class _Eof(_Msg):
    """A partition-EOF event at ``offset`` (the end, past trailing transaction markers)."""

    def __init__(self, topic, partition, offset):
        super().__init__(topic, partition, offset, b"")

    def error(self):
        from confluent_kafka import KafkaError

        return KafkaError(KafkaError._PARTITION_EOF)


def test_end_of_partition_commits_past_the_transaction_marker():
    """Message at 5, its commit marker at 6, end = 7: the group commits 7, so its lag is 0 at rest.
    Mesaj 5, işaretçi 6, son 7: grup 7'yi commit eder, beklemede gecikme 0 olur."""
    runner = _single_runner(lambda env, ctx: None, InMemoryProducer(transactional=True))
    runner._consumer = _FakePollKafka([_Msg("customer.registered", 0, 5, _value(uuid.uuid4())),
                                       _Eof("customer.registered", 0, 7),
                                       _Eof("customer.registered", 0, 7)], runner)
    runner.run()
    assert runner._consumer.async_commits == [("customer.registered", 0, 6)]
    assert runner._consumer.commits == [[("customer.registered", 0, 7)], [("customer.registered", 0, 7)]]
    assert runner._done == {("customer.registered", 0): 7}  # the duplicate EOF did not commit again


def test_end_of_partition_is_ignored_after_a_rewind():
    """A failed message is re-read: an EOF seen before it is processed again must not commit past it."""
    producer = InMemoryProducer(transactional=True)
    producer.fail = True  # the DLQ move fails → rewind
    runner = _single_runner(lambda env, ctx: (_ for _ in ()).throw(NonRetryableError("x")), producer)
    runner._consumer = _FakePollKafka([_Msg("customer.registered", 0, 5, _value(uuid.uuid4())),
                                       _Eof("customer.registered", 0, 7)], runner)
    import finflow_common.messaging.consumer as consumer_module

    original_sleep = consumer_module.time.sleep
    consumer_module.time.sleep = lambda s: None
    try:
        runner.run()
    finally:
        consumer_module.time.sleep = original_sleep
    assert runner._consumer.commits == [] and runner._done == {}


def test_batch_mode_commits_end_of_partition_only_after_the_batch():
    import contextlib

    runner, _ = _batch_runner(lambda env, ctx: None, contextlib.nullcontext)
    runner._consumer = _FakeKafka([[_Msg("customer.registered", 0, 5, _value(uuid.uuid4())),
                                    _Eof("customer.registered", 0, 7)]], runner)
    runner.run()
    assert runner._consumer.commits[:2] == [[("customer.registered", 0, 6)], [("customer.registered", 0, 7)]]


# ------------------------------------------------------------------------------------- wait for topics
class _Metadata:
    def __init__(self, names):
        self.topics = {n: type("T", (), {"error": None})() for n in names}


def test_runner_subscribes_only_after_every_topic_exists():
    """Strimzi creates topics asynchronously; a consumer must not subscribe before they exist (seen stuck on kind).
    Strimzi topic'leri eşzamansız oluşturur; tüketici topic'ler oluşmadan abone olmamalı."""
    runner = _single_runner(lambda env, ctx: None, InMemoryProducer())
    fake = _FakePollKafka([], runner)
    calls = []

    def list_topics(timeout):
        calls.append(timeout)
        return _Metadata(["customer.registered"] + (["retry.svc-group"] if len(calls) >= 3 else []))

    subscribed = []
    fake.list_topics = list_topics
    fake.subscribe = lambda topics, on_revoke=None: subscribed.append((len(calls), sorted(topics)))
    runner._consumer = fake
    original_wait = runner.stop_event.wait
    runner.stop_event.wait = lambda timeout=None: False  # no real sleeping / gerçek bekleme yok
    try:
        runner.run()
    finally:
        runner.stop_event.wait = original_wait
    assert subscribed == [(3, ["customer.registered", "retry.svc-group"])]
