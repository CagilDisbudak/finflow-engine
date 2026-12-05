"""Kafka producers (real and in-memory). / Kafka üreticileri (gerçek ve bellek içi)."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Protocol

from finflow_common.events.envelope import EventEnvelope
from finflow_common.messaging.errors import PublishError
from finflow_common.metrics import KAFKA_PUBLISHED
from finflow_common.tracing import inject_headers

Headers = list[tuple[str, bytes]]


@dataclass
class OutgoingMessage:
    topic: str
    key: str
    value: bytes
    headers: Headers = field(default_factory=list)
    ref: object | None = None  # caller reference (e.g. outbox row id)


class Producer(Protocol):
    def publish_batch(self, messages: list[OutgoingMessage], timeout: float = 15.0) -> list[Exception | None]:
        """Publish messages; return one result per message (None = acknowledged)."""

    def publish(self, topic: str, key: str, value: bytes, headers: Headers | None = None) -> None: ...

    def close(self) -> None: ...


def envelope_message(topic: str, envelope: EventEnvelope, ref: object | None = None) -> OutgoingMessage:
    return OutgoingMessage(topic, envelope.key, envelope.to_bytes(), inject_headers(envelope.kafka_headers()), ref)


class KafkaProducer:
    """Idempotent ``acks=all`` producer built on confluent-kafka. / Idempotent, ``acks=all`` üretici."""

    def __init__(
        self, bootstrap_servers: str, client_id: str, service: str | None = None, extra: dict[str, object] | None = None
    ) -> None:
        from confluent_kafka import Producer as _Producer

        config: dict[str, object] = {
            "bootstrap.servers": bootstrap_servers,
            "client.id": client_id,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": 5,
            "compression.type": "lz4",
            "message.timeout.ms": 15000,
        }
        config.update(extra or {})
        self._producer = _Producer(config)
        self._service = service or client_id
        self._lock = threading.Lock()

    def publish_batch(self, messages: list[OutgoingMessage], timeout: float = 15.0) -> list[Exception | None]:
        results: list[Exception | None] = [PublishError("not delivered")] * len(messages)

        def make_cb(index: int):
            def _cb(err, _msg) -> None:
                results[index] = PublishError(str(err)) if err else None

            return _cb

        with self._lock:
            for i, m in enumerate(messages):
                try:
                    self._producer.produce(
                        m.topic, key=m.key.encode(), value=m.value, headers=m.headers, on_delivery=make_cb(i)
                    )
                except BufferError:
                    self._producer.poll(0.5)
                    self._producer.produce(
                        m.topic, key=m.key.encode(), value=m.value, headers=m.headers, on_delivery=make_cb(i)
                    )
                except Exception as exc:
                    results[i] = PublishError(str(exc))
            remaining = self._producer.flush(timeout)
            if remaining:
                for i, r in enumerate(results):
                    if isinstance(r, PublishError) and str(r) == "not delivered":
                        results[i] = PublishError("flush timeout")
        for m, r in zip(messages, results, strict=True):
            if r is None:
                KAFKA_PUBLISHED.labels(self._service, m.topic).inc()
        return results

    def publish(self, topic: str, key: str, value: bytes, headers: Headers | None = None) -> None:
        [result] = self.publish_batch([OutgoingMessage(topic, key, value, headers or [])])
        if result is not None:
            raise result

    def close(self) -> None:
        self._producer.flush(10)


class InMemoryProducer:
    """Test double that records messages and can simulate broker outages.

    Mesajları kaydeden ve broker kesintisini simüle edebilen test aracı.
    """

    def __init__(self) -> None:
        self.messages: list[OutgoingMessage] = []
        self.fail = False
        self._lock = threading.Lock()

    def publish_batch(self, messages: list[OutgoingMessage], timeout: float = 15.0) -> list[Exception | None]:
        if self.fail:
            return [PublishError("simulated broker outage") for _ in messages]
        with self._lock:
            self.messages.extend(messages)
        return [None for _ in messages]

    def publish(self, topic: str, key: str, value: bytes, headers: Headers | None = None) -> None:
        [r] = self.publish_batch([OutgoingMessage(topic, key, value, headers or [])])
        if r is not None:
            raise r

    def close(self) -> None:
        return None

    def envelopes(self, topic: str | None = None) -> list[EventEnvelope]:
        return [EventEnvelope.from_bytes(m.value) for m in self.messages if topic is None or m.topic == topic]
