"""End-to-end consumer runtime (retry topic → DLQ) with MessageProcessor + InMemoryProducer.

MessageProcessor + InMemoryProducer ile tüketici çalışma zamanı (retry topic → DLQ).
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from finflow_common.chaos import Chaos
from finflow_common.messaging.consumer import MessageProcessor, Outcome
from finflow_common.messaging.producer import InMemoryProducer, envelope_message
from notification_service.consumers import NotificationConsumers
from notification_service.db import SessionLocal, messaging
from notification_service.models import Notification
from tests.conftest import FakeRedis
from tests.integration.helpers import notification_requested

pytestmark = pytest.mark.usefixtures("db")

GROUP = "notification-service"


def _processor(redis: FakeRedis, max_retries: int = 3) -> tuple[MessageProcessor, InMemoryProducer]:
    producer = InMemoryProducer()
    consumers = NotificationConsumers(SessionLocal, messaging,
                                      chaos=Chaos("notification", client=redis, ttl_cache=0))
    processor = MessageProcessor(service=GROUP, group_id=GROUP, handlers=consumers.handlers(),
                                 producer=producer, max_retries=max_retries)
    return processor, producer


def _count() -> int:
    with SessionLocal() as s:
        return int(s.execute(select(func.count()).select_from(Notification)).scalar_one())


def test_chaos_failure_goes_to_retry_topic_then_dlq():
    redis = FakeRedis({"chaos:notification:fail_processing": "1"})
    processor, producer = _processor(redis, max_retries=3)
    msg = envelope_message("notification.requested", notification_requested())

    outcome = processor.process(msg.topic, msg.key, msg.value, msg.headers)
    assert outcome == Outcome.RETRIED
    for _ in range(3):
        last = producer.messages[-1]
        assert last.topic == f"retry.{GROUP}"
        outcome = processor.process(last.topic, last.key, last.value, last.headers)
    assert outcome == Outcome.DEAD_LETTERED
    assert producer.messages[-1].topic == f"dlq.{GROUP}"
    assert [m.topic for m in producer.messages].count(f"retry.{GROUP}") == 3
    assert _count() == 0


def test_retry_succeeds_after_fault_clears():
    redis = FakeRedis({"chaos:notification:fail_processing": "1"})
    processor, producer = _processor(redis)
    msg = envelope_message("notification.requested", notification_requested())
    assert processor.process(msg.topic, msg.key, msg.value, msg.headers) == Outcome.RETRIED
    redis.values.clear()
    retry = producer.messages[-1]
    assert processor.process(retry.topic, retry.key, retry.value, retry.headers) == Outcome.PROCESSED
    assert _count() == 2


def test_unknown_template_goes_straight_to_dlq():
    processor, producer = _processor(FakeRedis())
    msg = envelope_message("notification.requested", notification_requested(template="NOPE"))
    assert processor.process(msg.topic, msg.key, msg.value, msg.headers) == Outcome.DEAD_LETTERED
    assert [m.topic for m in producer.messages] == [f"dlq.{GROUP}"]


def test_duplicate_delivery_is_processed_once():
    processor, _ = _processor(FakeRedis())
    msg = envelope_message("notification.requested", notification_requested())
    assert processor.process(msg.topic, msg.key, msg.value, msg.headers) == Outcome.PROCESSED
    assert processor.process(msg.topic, msg.key, msg.value, msg.headers) == Outcome.PROCESSED
    assert _count() == 2
