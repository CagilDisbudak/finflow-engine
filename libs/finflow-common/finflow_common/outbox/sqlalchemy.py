"""Transactional outbox and inbox for SQLAlchemy services.

SQLAlchemy servisleri için transactional outbox ve inbox.

* ``add_to_outbox(session, envelope)`` writes the event in the **same** transaction as the business
  change. / Olay, iş değişikliğiyle **aynı** veritabanı işleminde yazılır.
* ``claim_event(session, consumer, envelope)`` returns ``False`` if the event was already processed by
  this consumer (idempotent consumer). / Olay daha önce işlendi ise ``False`` döner.
* ``OutboxRelay`` publishes pending rows in id order with retries and backoff.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Mapped, Session, aliased, mapped_column, sessionmaker

from finflow_common.chaos import Chaos
from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.errors import TransactionAborted, has_culprit
from finflow_common.messaging.producer import Producer, envelope_message
from finflow_common.metrics import KAFKA_DUPLICATES, OUTBOX_PENDING, OUTBOX_PUBLISH_FAILURES
from finflow_common.outbox.cdc import CdcSweeper, outbox_publisher
from finflow_common.outbox.locking import relay_lock_key
from finflow_common.resilience import backoff_delay

log = get_logger(__name__)

JsonType = JSON().with_variant(JSONB(), "postgresql")


def make_messaging_models(base: Any) -> tuple[Any, Any]:
    """Create ``OutboxMessage`` and ``ProcessedEvent`` ORM models bound to a service's declarative base.

    Servisin declarative base'ine bağlı outbox ve processed_events modellerini oluşturur.
    """

    class OutboxMessage(base):  # type: ignore[misc, valid-type]
        __tablename__ = "outbox_messages"
        __table_args__ = (
            Index("ix_outbox_pending", "available_at", "id", postgresql_where=text("status = 'PENDING'")),
        )
        id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
        event_id: Mapped[uuid.UUID] = mapped_column(Uuid, unique=True, nullable=False)
        topic: Mapped[str] = mapped_column(String(200), nullable=False)
        message_key: Mapped[str] = mapped_column(String(200), nullable=False)
        event_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
        payload: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
        headers: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
        status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING")
        attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
        last_error: Mapped[str | None] = mapped_column(Text)
        available_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), nullable=False, server_default=func.now()
        )
        created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
        published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    class ProcessedEvent(base):  # type: ignore[misc, valid-type]
        __tablename__ = "processed_events"
        __table_args__ = (Index("uq_processed_consumer_event", "consumer", "event_id", unique=True),)
        id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
        consumer: Mapped[str] = mapped_column(String(100), nullable=False)
        event_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
        event_type: Mapped[str] = mapped_column(String(100), nullable=False)
        processed_at: Mapped[datetime] = mapped_column(
            DateTime(timezone=True), nullable=False, server_default=func.now()
        )

    return OutboxMessage, ProcessedEvent


class Messaging:
    """Bundles the outbox/inbox models of one service. / Bir servisin outbox/inbox modellerini toplar."""

    def __init__(self, base: Any, service: str) -> None:
        self.service = service
        self.OutboxMessage, self.ProcessedEvent = make_messaging_models(base)

    # ---------------------------------------------------------------- outbox
    def add(self, session: Session, envelope: EventEnvelope, topic: str | None = None) -> None:
        """Stage an event in the current transaction. / Olayı mevcut işleme ekler."""
        session.add(
            self.OutboxMessage(
                event_id=envelope.event_id,
                topic=topic or topic_for(envelope.event_type),
                message_key=envelope.key,
                event_type=envelope.event_type,
                payload=envelope.model_dump(mode="json"),
                headers={},
                status="PENDING",
                attempts=0,
            )
        )

    # ----------------------------------------------------------------- inbox
    def claim(self, session: Session, consumer: str, envelope: EventEnvelope) -> bool:
        """Record the event as processed; ``False`` if it was already processed (duplicate)."""
        table = self.ProcessedEvent.__table__
        stmt = (
            insert(table)
            .values(consumer=consumer, event_id=envelope.event_id, event_type=envelope.event_type)
            .on_conflict_do_nothing(index_elements=["consumer", "event_id"])
            .returning(table.c.id)
        )
        inserted = session.execute(stmt).first() is not None
        if not inserted:
            KAFKA_DUPLICATES.labels(self.service, envelope.event_type).inc()
            log.info("duplicate_event_skipped", event_id=str(envelope.event_id), event_type=envelope.event_type)
        return inserted

    # ----------------------------------------------------------------- stats
    def stats(self, session: Session) -> dict[str, Any]:
        model = self.OutboxMessage
        rows = session.execute(select(model.status, func.count()).group_by(model.status)).all()
        counts = {status: int(n) for status, n in rows}
        oldest = session.execute(select(func.min(model.created_at)).where(model.status == "PENDING")).scalar()
        age = (datetime.now(UTC) - oldest).total_seconds() if oldest else 0.0
        return {
            "service": self.service,
            "pending": counts.get("PENDING", 0),
            "failed": counts.get("FAILED", 0),
            "published": counts.get("PUBLISHED", 0),
            "discarded": counts.get("DISCARDED", 0),
            "oldest_pending_age_seconds": round(age, 3),
        }


class OutboxRelay:
    """Publishes pending outbox rows to Kafka. / Bekleyen outbox kayıtlarını Kafka'ya yayımlar.

    * Several relay instances may run (one per worker replica); a transaction-scoped advisory lock lets only one
      of them publish at a time so events of the same key reach Kafka in commit order (see ``locking``).
    * Rows are marked ``PUBLISHED`` only after broker acknowledgement → at-least-once.
    * Failures increment ``attempts`` and push ``available_at`` with exponential backoff; after
      ``max_attempts`` the row becomes ``FAILED`` (visible to reconciliation, can be re-queued).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        messaging: Messaging,
        producer: Producer,
        *,
        batch_size: int = 500,
        max_attempts: int = 20,
        chaos: Chaos | None = None,
        single_active: bool = True,
    ) -> None:
        self.session_factory = session_factory
        self.single_active = single_active
        self.last_failed = 0  # rows of the last round that could not be published
        self._lock_key = relay_lock_key(messaging.service)
        self.messaging = messaging
        self.producer = producer
        self.batch_size = batch_size
        self.max_attempts = max_attempts
        self.chaos = chaos
        # OUTBOX_PUBLISHER=cdc: Debezium publishes, run_once() only marks confirmed rows (see outbox.cdc).
        # OUTBOX_PUBLISHER=cdc: Debezium yayımlar, run_once() yalnızca onaylanan satırları işaretler.
        self.cdc = (
            CdcSweeper(_sa_query(session_factory), messaging.service, table=messaging.OutboxMessage.__tablename__)
            if outbox_publisher() == "cdc" else None
        )

    def run_once(self) -> int:
        if self.cdc is not None:
            self.last_failed = 0
            return self.cdc.tick()
        model = self.messaging.OutboxMessage
        published = 0
        self.last_failed = 0
        with self.session_factory() as session, session.begin():
            if self.single_active and session.get_bind().dialect.name == "postgresql":
                if not session.execute(select(func.pg_try_advisory_xact_lock(self._lock_key))).scalar():
                    return 0  # another replica is publishing this round / başka bir kopya yayımlıyor
            # A row whose key still has an *earlier* row waiting for its retry backoff is held back, so a later
            # event of a payment never overtakes an earlier one after a broker outage.
            # Aynı anahtarın daha önceki bir satırı geri çekilmedeyse sonraki satır bekletilir (sıra korunur).
            earlier = aliased(model)
            held_back = (
                select(earlier.id)
                .where(earlier.message_key == model.message_key, earlier.status == "PENDING",
                       earlier.id < model.id, earlier.available_at > func.now())
                .exists()
            )
            rows = (
                session.execute(
                    select(model)
                    .where(model.status == "PENDING", model.available_at <= func.now(), ~held_back)
                    .order_by(model.id)
                    .limit(self.batch_size)
                    .with_for_update(skip_locked=True)
                )
                .scalars()
                .all()
            )
            if not rows:
                self._update_gauge(session)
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
                    self.producer.publish_batch(messages)  # deliberate duplicates / bilinçli kopyalar
            # Use the database clock for scheduling (avoids host/DB clock skew).
            # Zamanlama için veritabanı saati kullanılır (saat kaymasını önler).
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
                    row.available_at = func.now() + timedelta(seconds=backoff_delay(row.attempts, 0.5, 60))
                    if row.attempts >= self.max_attempts:
                        row.status = "FAILED"
                    OUTBOX_PUBLISH_FAILURES.labels(self.messaging.service).inc()
            if published_ids:
                # One statement for the whole batch instead of one UPDATE per row (measured bottleneck under load).
                # Satır başına UPDATE yerine tek ifade (yük altında ölçülen darboğaz).
                session.execute(
                    update(model)
                    .where(model.id.in_(published_ids))
                    .values(status="PUBLISHED", published_at=func.now(), last_error=None)
                    .execution_options(synchronize_session=False)
                )
                published = len(published_ids)
            if published < len(rows):
                self.last_failed = len(rows) - published
                log.warning("outbox_publish_partial", published=published, failed=len(rows) - published)
        return published

    def _update_gauge(self, session: Session) -> None:
        model = self.messaging.OutboxMessage
        pending = session.execute(select(func.count()).where(model.status == "PENDING")).scalar() or 0
        OUTBOX_PENDING.labels(self.messaging.service).set(pending)

    def run_forever(self, stop_event: threading.Event, interval: float = 0.25) -> None:
        log.info("outbox_relay_started", service=self.messaging.service, publisher=outbox_publisher())
        failures = 0
        while not stop_event.is_set():
            try:
                n = self.run_once()
                failed = self.last_failed > 0
            except Exception as exc:
                log.error("outbox_relay_error", error=str(exc))
                n, failed = 0, True
            failures = failures + 1 if (failed and n == 0) else 0
            if failures:
                # A replica that cannot reach the broker backs off, so it does not keep the relay lock from
                # healthy replicas. / Broker'a ulaşamayan kopya geri çekilir; sağlıklı kopyaları engellemez.
                stop_event.wait(min(30.0, 2.0 ** failures))
            elif n == 0:
                stop_event.wait(interval)
        log.info("outbox_relay_stopped", service=self.messaging.service)


def _sa_query(session_factory: sessionmaker[Session]) -> Any:
    def query(sql: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        with session_factory() as session, session.begin():
            result = session.connection().exec_driver_sql(sql, params)
            return [tuple(r) for r in result.fetchall()] if result.returns_rows else []

    return query


def requeue_failed(session: Session, messaging: Messaging) -> int:
    """Move FAILED rows back to PENDING (operator action). / FAILED kayıtları tekrar kuyruğa alır."""
    model = messaging.OutboxMessage
    rows = session.execute(select(model).where(model.status == "FAILED")).scalars().all()
    for r in rows:
        r.status = "PENDING"
        r.attempts = 0
        r.available_at = func.now()
    return len(rows)

