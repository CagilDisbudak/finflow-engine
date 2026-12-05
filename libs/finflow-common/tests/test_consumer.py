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
