"""Kafka handlers: every message → ``event_log`` + idempotent projections.

Kafka işleyicileri: her mesaj → ``event_log`` + idempotent projeksiyonlar.

The reporting consumer subscribes to **every** catalog topic and to all ``dlq.*`` topics.
Raporlama tüketicisi katalogdaki **tüm** topic'lere ve tüm ``dlq.*`` topic'lerine abonedir.
"""

from __future__ import annotations

from django.conf import settings
from django.db import close_old_connections, connection, transaction

from finflow_common.events.catalog import CONSUMER_GROUPS, TOPICS, dlq_topic
from finflow_common.events.envelope import EventEnvelope
from finflow_common.messaging.consumer import Handler, MessageContext, MessageProcessor, Outcome
from finflow_common.messaging.producer import Producer
from finflow_common.metrics import KAFKA_CONSUMED
from finflow_common.outbox.django_app.services import claim_event

from events.services import record_dlq_message, record_event
from projections.services import PROJECTED_TYPES, apply_projection

CONSUMER = "reporting-service"


def subscribed_topics() -> list[str]:
    """All catalog topics + every consumer group's DLQ. / Tüm katalog topic'leri + tüm DLQ'lar."""
    return sorted(TOPICS) + sorted(dlq_topic(group) for group in CONSUMER_GROUPS.values())


def recycle_connections() -> None:
    """Drop broken/expired DB connections in long-lived worker threads (never inside a transaction).

    Uzun ömürlü işçi thread'lerinde bozuk DB bağlantılarını kapatır (işlem içindeyken asla).
    """
    if not connection.in_atomic_block:
        close_old_connections()


def handle_event(env: EventEnvelope, ctx: MessageContext) -> None:
    """Log the event and update projections in **one** transaction (at-most-once effect per event).

    Olayı kaydeder ve projeksiyonları **tek** işlemde günceller (olay başına en fazla bir kez etki).
    """
    recycle_connections()
    with transaction.atomic():
        if not record_event(env, ctx):
            return  # duplicate delivery (same topic + event_id) / tekrar teslimat
        if env.event_type in PROJECTED_TYPES and claim_event(CONSUMER, env, service=settings.SERVICE_NAME):
            apply_projection(env)


class _CatchAllHandlers(dict):
    """Routes every event type (even ones unknown to the catalog) to one handler."""

    def __init__(self, handler: Handler) -> None:
        super().__init__()
        self._handler = handler

    def get(self, key: object, default: object = None) -> Handler:  # type: ignore[override]
        return self._handler


class ReportingMessageProcessor(MessageProcessor):
    """``MessageProcessor`` that records DLQ messages verbatim instead of processing them.

    DLQ mesajlarını işlemek yerine olduğu gibi kaydeden işlemci. A DLQ message is never retried or
    dead-lettered again – otherwise an invalid message on ``dlq.reporting-service`` would loop forever.
    Bir DLQ mesajı asla yeniden denenmez veya tekrar DLQ'ya gönderilmez (sonsuz döngüyü önler).
    """

    def process(self, topic: str, key: str | None, value: bytes, headers=None,  # noqa: ANN001
                partition: int | None = None, offset: int | None = None, forward=None) -> Outcome:  # noqa: ANN001
        if topic.startswith("dlq."):
            recycle_connections()
            record_dlq_message(topic, key, value, headers, partition, offset)
            KAFKA_CONSUMED.labels(self.service, topic, "dlq", Outcome.PROCESSED).inc()
            return Outcome.PROCESSED
        return super().process(topic, key, value, headers, partition, offset, forward=forward)


def build_processor(producer: Producer) -> ReportingMessageProcessor:
    return ReportingMessageProcessor(
        service=settings.SERVICE_NAME,
        group_id=settings.CONSUMER_GROUP,
        handlers=_CatchAllHandlers(handle_event),
        producer=producer,
        max_retries=settings.KAFKA_MAX_RETRIES,
    )
