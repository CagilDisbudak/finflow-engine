"""Outbox / inbox operations and relay for Django services.

Django servisleri için outbox/inbox işlemleri ve relay.
Call ``add_to_outbox`` and ``claim_event`` inside ``transaction.atomic()``.
"""

from __future__ import annotations

import threading
from datetime import timedelta
from typing import Any

from django.db import IntegrityError, connection, transaction
from django.db.models import Count, Exists, Min, OuterRef
from django.utils import timezone

from finflow_common.chaos import Chaos
from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.errors import TransactionAborted, has_culprit
from finflow_common.messaging.producer import Producer, envelope_message
from finflow_common.metrics import KAFKA_DUPLICATES, OUTBOX_PENDING, OUTBOX_PUBLISH_FAILURES
from finflow_common.outbox.cdc import CdcSweeper, outbox_publisher
from finflow_common.outbox.django_app.models import OutboxMessage, ProcessedEvent
from finflow_common.outbox.locking import relay_lock_key
from finflow_common.resilience import backoff_delay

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
        "discarded": counts.get("DISCARDED", 0),
        "oldest_pending_age_seconds": round(age, 3),
    }


def _django_query(sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
    with transaction.atomic(), connection.cursor() as cur:
        cur.execute(sql, params)
        return [tuple(r) for r in cur.fetchall()] if cur.description else []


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
        single_active: bool = True,
    ) -> None:
        self.producer = producer
        self.service = service
        self.single_active = single_active
        self._lock_key = relay_lock_key(service)
        self.last_failed = 0  # rows of the last round that could not be published
        self.batch_size = batch_size
        self.max_attempts = max_attempts
        self.chaos = chaos
        # OUTBOX_PUBLISHER=cdc: Debezium publishes, run_once() only marks confirmed rows (see outbox.cdc).
        # OUTBOX_PUBLISHER=cdc: Debezium yayımlar, run_once() yalnızca onaylanan satırları işaretler.
        self.cdc = (
            CdcSweeper(_django_query, service, table=OutboxMessage._meta.db_table)
            if outbox_publisher() == "cdc" else None
        )

    def run_once(self) -> int:
        if self.cdc is not None:
            self.last_failed = 0
            return self.cdc.tick()
        published = 0
        self.last_failed = 0
        with transaction.atomic():
            if self.single_active and connection.vendor == "postgresql":
                with connection.cursor() as cur:
                    cur.execute("SELECT pg_try_advisory_xact_lock(%s)", [self._lock_key])
                    if not cur.fetchone()[0]:
                        return 0  # another replica is publishing this round / başka bir kopya yayımlıyor
            now = timezone.now()
            # Hold back rows whose key has an earlier row still in retry backoff (keeps per-key order).
            # Aynı anahtarın önceki satırı geri çekilmedeyse sonraki satır bekletilir (anahtar bazlı sıra).
            held_back = OutboxMessage.objects.filter(
                message_key=OuterRef("message_key"), status="PENDING", id__lt=OuterRef("id"), available_at__gt=now
            )
            rows = list(
                OutboxMessage.objects.select_for_update(skip_locked=True)
                .filter(status="PENDING", available_at__lte=now)
                .exclude(Exists(held_back))
                .order_by("id")[: self.batch_size]
            )
            if not rows:
                OUTBOX_PENDING.labels(self.service).set(OutboxMessage.objects.filter(status="PENDING").count())
                return 0
            if self.chaos is not None:
                self.chaos.delay("outbox_delay_ms")
            # Validate once per row; headers carry metadata, trace context and the schema-registry id.
            # Satır başına tek doğrulama; başlıklar meta veri, iz bağlamı ve şema kaydı kimliğini taşır.
            messages = [envelope_message(r.topic, EventEnvelope.model_validate(r.payload), r.id, r.message_key)
                        for r in rows]
            if self.chaos is not None and self.chaos.active("fail_publish"):
                results: list[Exception | None] = [ConnectionError("chaos: broker unreachable") for _ in rows]
            else:
                results = self.producer.publish_batch(messages)
                if self.chaos is not None and self.chaos.active("duplicate_publish"):
                    self.producer.publish_batch(messages)
            now = timezone.now()
            published_ids: list[int] = []
            culprit = has_culprit(results)
            for row, result in zip(rows, results, strict=True):
                if result is None:
                    published_ids.append(row.id)
                elif culprit and isinstance(result, TransactionAborted):
                    continue  # collateral of an aborted transaction: retried next round, no attempt counted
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
            self.last_failed = len(rows) - len(published_ids)
        return published

    def run_forever(self, stop_event: threading.Event, interval: float = 0.25) -> None:
        from django.db import close_old_connections

        log.info("outbox_relay_started", service=self.service, publisher=outbox_publisher())
        failures = 0
        while not stop_event.is_set():
            # Long-running thread: recycle broken/expired connections like a request cycle would.
            # Uzun ömürlü thread: kopmuş veya süresi dolmuş bağlantıları yenile.
            close_old_connections()
            try:
                n = self.run_once()
                failed = self.last_failed > 0
            except Exception as exc:
                log.error("outbox_relay_error", error=str(exc))
                n, failed = 0, True
            failures = failures + 1 if (failed and n == 0) else 0
            if failures:
                # Back off so a replica that cannot reach the broker does not hold the relay lock from healthy ones.
                # Broker'a ulaşamayan kopya geri çekilir; sağlıklı kopyaları kilitten mahrum bırakmaz.
                stop_event.wait(min(30.0, 2.0 ** failures))
            elif n == 0:
                stop_event.wait(interval)
