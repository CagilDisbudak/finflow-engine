"""Outbox / inbox operations and relay for Django services.

Django servisleri için outbox/inbox işlemleri ve relay.
Call ``add_to_outbox`` and ``claim_event`` inside ``transaction.atomic()``.
"""

from __future__ import annotations

import threading
import time
from datetime import timedelta
from typing import Any

from django.db import IntegrityError, transaction
from django.db.models import Count, Min
from django.utils import timezone

from finflow_common.chaos import Chaos
from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.producer import OutgoingMessage, Producer
from finflow_common.metrics import KAFKA_DUPLICATES, OUTBOX_PENDING, OUTBOX_PUBLISH_FAILURES
from finflow_common.outbox.django_app.models import OutboxMessage, ProcessedEvent
from finflow_common.resilience import backoff_delay
from finflow_common.tracing import inject_headers

log = get_logger(__name__)


def add_to_outbox(envelope: EventEnvelope, topic: str | None = None) -> OutboxMessage:
    """Stage an event inside the caller's transaction. / Olayı çağıranın işlemine ekler."""
    return OutboxMessage.objects.create(
        event_id=envelope.event_id,
        topic=topic or topic_for(envelope.event_type),
        message_key=envelope.key,
        event_type=envelope.event_type,
        payload=envelope.model_dump(mode="json"),
        headers={},
    )


def claim_event(consumer: str, envelope: EventEnvelope, service: str = "django") -> bool:
    """Insert into processed_events; ``False`` when the event is a duplicate.

    Uses a savepoint so a duplicate does not abort the outer transaction.
    """
    try:
        with transaction.atomic():
            ProcessedEvent.objects.create(consumer=consumer, event_id=envelope.event_id, event_type=envelope.event_type)
        return True
    except IntegrityError:
        KAFKA_DUPLICATES.labels(service, envelope.event_type).inc()
        log.info("duplicate_event_skipped", event_id=str(envelope.event_id), event_type=envelope.event_type)
        return False


def outbox_stats(service: str) -> dict[str, Any]:
    counts = {r["status"]: r["n"] for r in OutboxMessage.objects.values("status").annotate(n=Count("id"))}
    oldest = OutboxMessage.objects.filter(status="PENDING").aggregate(m=Min("created_at"))["m"]
    age = (timezone.now() - oldest).total_seconds() if oldest else 0.0
    return {
        "service": service,
        "pending": counts.get("PENDING", 0),
        "failed": counts.get("FAILED", 0),
        "published": counts.get("PUBLISHED", 0),
        "oldest_pending_age_seconds": round(age, 3),
    }


class DjangoOutboxRelay:
    """Same semantics as the SQLAlchemy relay. / SQLAlchemy relay ile aynı semantik."""

    def __init__(
        self,
        producer: Producer,
        service: str,
        *,
        batch_size: int = 500,
        max_attempts: int = 20,
        chaos: Chaos | None = None,
    ) -> None:
        self.producer = producer
        self.service = service
        self.batch_size = batch_size
        self.max_attempts = max_attempts
        self.chaos = chaos

    def run_once(self) -> int:
        published = 0
        with transaction.atomic():
            rows = list(
                OutboxMessage.objects.select_for_update(skip_locked=True)
                .filter(status="PENDING", available_at__lte=timezone.now())
                .order_by("id")[: self.batch_size]
            )
            if not rows:
                OUTBOX_PENDING.labels(self.service).set(OutboxMessage.objects.filter(status="PENDING").count())
                return 0
            if self.chaos is not None:
                self.chaos.delay("outbox_delay_ms")
            messages = []
            for r in rows:
                env = EventEnvelope.model_validate(r.payload)
                messages.append(
                    OutgoingMessage(r.topic, r.message_key, env.to_bytes(), inject_headers(env.kafka_headers()), r.id)
                )
            if self.chaos is not None and self.chaos.active("fail_publish"):
                results: list[Exception | None] = [ConnectionError("chaos: broker unreachable") for _ in rows]
            else:
                results = self.producer.publish_batch(messages)
                if self.chaos is not None and self.chaos.active("duplicate_publish"):
                    self.producer.publish_batch(messages)
            now = timezone.now()
            published_ids: list[int] = []
            for row, result in zip(rows, results, strict=True):
                if result is None:
                    published_ids.append(row.id)
                else:
                    row.attempts += 1
                    row.last_error = str(result)[:1000]
                    row.available_at = now + timedelta(seconds=backoff_delay(row.attempts, 0.5, 60))
                    if row.attempts >= self.max_attempts:
                        row.status = "FAILED"
                    OUTBOX_PUBLISH_FAILURES.labels(self.service).inc()
                    row.save(update_fields=["status", "last_error", "attempts", "available_at"])
            if published_ids:
                # Single bulk UPDATE per batch. / Toplu tek UPDATE.
                published = OutboxMessage.objects.filter(id__in=published_ids).update(
                    status="PUBLISHED", published_at=now, last_error=None
                )
        return published

    def run_forever(self, stop_event: threading.Event, interval: float = 0.25) -> None:
        from django.db import close_old_connections

        log.info("outbox_relay_started", service=self.service)
        while not stop_event.is_set():
            # Long-running thread: recycle broken/expired connections like a request cycle would.
            # Uzun ömürlü thread: kopmuş veya süresi dolmuş bağlantıları yenile.
            close_old_connections()
            try:
                n = self.run_once()
            except Exception as exc:
                log.error("outbox_relay_error", error=str(exc))
                n = 0
                time.sleep(2)
            if n == 0:
                stop_event.wait(interval)
