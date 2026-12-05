"""Test helpers shared by several modules. / Birden çok test modülünün kullandığı yardımcılar."""

from __future__ import annotations

from typing import Any

from finflow_common.events.envelope import EventEnvelope
from finflow_common.messaging.consumer import MessageProcessor
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import OutboxMessage
from finflow_common.outbox.django_app.services import DjangoOutboxRelay

from audit.consumers import handlers

STRONG_PASSWORD = "S3cure!passWord"


def outbox_envelopes(event_type: str | None = None) -> list[EventEnvelope]:
    rows = OutboxMessage.objects.order_by("id")
    if event_type:
        rows = rows.filter(event_type=event_type)
    return [EventEnvelope.model_validate(r.payload) for r in rows]


def audit_payloads(action: str | None = None) -> list[dict[str, Any]]:
    payloads = [e.payload for e in outbox_envelopes("audit.recorded")]
    return [p for p in payloads if action is None or p["action"] == action]


def make_processor(producer: InMemoryProducer | None = None) -> MessageProcessor:
    return MessageProcessor(service="identity-service", group_id="identity-service", handlers=handlers(),
                            producer=producer or InMemoryProducer(), max_retries=5, backoff_base=0.01)


def relay_outbox_to_audit_store() -> InMemoryProducer:
    """Outbox → (in-memory broker) → audit consumer, like the worker does with Kafka."""
    broker = InMemoryProducer()
    relay = DjangoOutboxRelay(broker, "identity-service")
    while relay.run_once():
        pass
    processor = make_processor()
    for message in broker.messages:
        if message.topic == "audit.recorded":
            processor.process(message.topic, message.key, message.value, message.headers)
    return broker


class FakeRedis:
    """Minimal Redis stand-in for ``finflow_common.chaos.Chaos(client=...)``."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = values or {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)
