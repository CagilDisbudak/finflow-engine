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
