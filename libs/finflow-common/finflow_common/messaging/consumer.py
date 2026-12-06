"""Kafka consumer runtime with retry topic, exponential backoff and DLQ.

Retry topic, üstel geri çekilme ve DLQ destekli Kafka tüketici çalışma zamanı.

Delivery is at-least-once: offsets are committed only after the handler (and its DB transaction)
finished. Handlers must be idempotent – use the inbox helpers (``processed_events``).
Teslimat en az bir kezdir; ofset yalnızca işleyici ve veritabanı işlemi bittikten sonra işlenir.

Read-process-write: with a transactional producer, moving a failed message to the retry/DLQ topic and committing
its offset happen in ONE Kafka transaction, so a crash can neither lose the message nor forward it twice.
Consumers read with ``isolation.level=read_committed`` and never see messages of aborted transactions.
Read-process-write: transaction'lı üreticiyle başarısız mesajın retry/DLQ topic'ine taşınması ve ofsetinin commit
edilmesi TEK Kafka transaction'ıdır; çökme mesajı ne kaybettirir ne de iki kez iletir. Tüketiciler
``read_committed`` okur ve iptal edilmiş transaction'ların mesajlarını hiç görmez.
"""

from __future__ import annotations

import json
import os
import random
import signal
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import trace
from pydantic import ValidationError

from finflow_common.context import causation_id_var, correlation_id_var
from finflow_common.events.catalog import EVENT_TYPES, dlq_topic, retry_topic
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.errors import NonRetryableError
from finflow_common.messaging.producer import OutgoingMessage, Producer
from finflow_common.metrics import KAFKA_CONSUMED, KAFKA_HANDLER_LATENCY
from finflow_common.tracing import extract_context, get_tracer

log = get_logger(__name__)

Headers = list[tuple[str, bytes]]


@dataclass
class MessageContext:
    topic: str
    original_topic: str
    partition: int | None = None
    offset: int | None = None
    attempt: int = 0
    headers: Headers = field(default_factory=list)
    # Set by the runner: forwards a retry/DLQ message together with this message's offset (one transaction).
    # Runner tarafından atanır: retry/DLQ mesajını bu mesajın ofsetiyle birlikte (tek transaction) iletir.
    forward: Callable[[OutgoingMessage], None] | None = field(default=None, repr=False)


Handler = Callable[[EventEnvelope, MessageContext], None]


class Outcome(StrEnum):
    PROCESSED = "processed"
    IGNORED = "ignored"
    RETRIED = "retried"
    DEAD_LETTERED = "dead_lettered"


def _header(headers: Headers | None, name: str) -> str | None:
    for k, v in headers or []:
        if k == name and v is not None:
            return v.decode() if isinstance(v, bytes) else str(v)
    return None


def _is_partition_eof(msg: Any) -> bool:
    try:
        from confluent_kafka import KafkaError

        return msg.error() is not None and msg.error().code() == KafkaError._PARTITION_EOF
    except ImportError:  # pragma: no cover - confluent-kafka is optional for unit tests
        return False


def retry_backoff_seconds(attempt: int, base: float = 1.0, cap: float = 60.0) -> float:
    """Delay before retry ``attempt`` (1-based): 1s, 2s, 4s, 8s, 16s … ± 10 % jitter."""
    raw = min(cap, base * (2 ** (attempt - 1)))
    return raw + random.uniform(0, raw * 0.1)


class MessageProcessor:
    """Broker-agnostic processing core (unit-testable). / Broker'dan bağımsız işleme çekirdeği."""

    def __init__(
        self,
        *,
        service: str,
        group_id: str,
        handlers: dict[str, Handler],
        producer: Producer,
        max_retries: int = 5,
        backoff_base: float = 1.0,
    ) -> None:
        self.service = service
        self.group_id = group_id
        self.handlers = handlers
        self.producer = producer
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.retry_topic = retry_topic(group_id)
        self.dlq_topic = dlq_topic(group_id)

    def process(
        self,
        topic: str,
        key: str | None,
        value: bytes,
        headers: Headers | None = None,
        partition: int | None = None,
        offset: int | None = None,
        forward: Callable[[OutgoingMessage], None] | None = None,
    ) -> Outcome:
        headers = list(headers or [])
        is_retry = topic == self.retry_topic
        original_topic = _header(headers, "x-original-topic") if is_retry else topic
        attempt = int(_header(headers, "x-attempt") or 0) if is_retry else 0
        ctx = MessageContext(topic, original_topic or topic, partition, offset, attempt, headers, forward)

        try:
            envelope = EventEnvelope.from_bytes(value)
        except (ValidationError, ValueError, json.JSONDecodeError) as exc:
            self._dead_letter(ctx, key, value, headers, f"invalid envelope: {exc}")
            KAFKA_CONSUMED.labels(self.service, ctx.original_topic, "unknown", Outcome.DEAD_LETTERED).inc()
            return Outcome.DEAD_LETTERED

        handler = self.handlers.get(envelope.event_type)
        if handler is None:
            KAFKA_CONSUMED.labels(self.service, ctx.original_topic, envelope.event_type, Outcome.IGNORED).inc()
            return Outcome.IGNORED

        spec = EVENT_TYPES.get(envelope.event_type)
        if spec is not None and envelope.schema_version > spec.version:
            self._dead_letter(ctx, key, value, headers, f"unsupported schema_version {envelope.schema_version}")
            return Outcome.DEAD_LETTERED

        cid_token = correlation_id_var.set(envelope.correlation_id)
        cause_token = causation_id_var.set(str(envelope.event_id))
        otel_token = otel_context.attach(extract_context(headers))
        started = time.perf_counter()
        try:
            with get_tracer(self.service).start_as_current_span(
                f"consume {envelope.event_type}",
                kind=trace.SpanKind.CONSUMER,
                attributes={
                    "messaging.system": "kafka",
                    "messaging.destination": ctx.original_topic,
                    "messaging.message_id": str(envelope.event_id),
                    "finflow.attempt": attempt,
                },
            ):
                handler(envelope, ctx)
            outcome = Outcome.PROCESSED
        except NonRetryableError as exc:
            log.warning("handler_non_retryable", event_type=envelope.event_type, error=str(exc))
            self._dead_letter(ctx, key, value, headers, f"non-retryable: {exc}")
            outcome = Outcome.DEAD_LETTERED
        except Exception as exc:
            outcome = self._retry_or_dead_letter(ctx, key, value, headers, exc, envelope.event_type)
        finally:
            KAFKA_HANDLER_LATENCY.labels(self.service, envelope.event_type).observe(time.perf_counter() - started)
            otel_context.detach(otel_token)
            causation_id_var.reset(cause_token)
            correlation_id_var.reset(cid_token)
        KAFKA_CONSUMED.labels(self.service, ctx.original_topic, envelope.event_type, outcome).inc()
        return outcome

    def _retry_or_dead_letter(
        self, ctx: MessageContext, key: str | None, value: bytes, headers: Headers, exc: Exception, event_type: str
    ) -> Outcome:
        next_attempt = ctx.attempt + 1
        if next_attempt > self.max_retries:
            log.error("handler_failed_dead_letter", event_type=event_type, attempt=ctx.attempt, error=str(exc))
            self._dead_letter(ctx, key, value, headers, f"max retries exceeded: {exc}")
            return Outcome.DEAD_LETTERED
        delay = retry_backoff_seconds(next_attempt, self.backoff_base)
        not_before = time.time() + delay
        log.warning(
            "handler_failed_retry", event_type=event_type, attempt=next_attempt, delay_s=round(delay, 2), error=str(exc)
        )
        retry_headers = [(k, v) for k, v in headers if not k.startswith("x-")] + [
            ("x-original-topic", ctx.original_topic.encode()),
            ("x-attempt", str(next_attempt).encode()),
            ("x-not-before", f"{not_before:.3f}".encode()),
            ("x-error", str(exc)[:500].encode()),
        ]
        self._publish(OutgoingMessage(self.retry_topic, key or "", value, retry_headers), ctx)
        return Outcome.RETRIED

    def _dead_letter(self, ctx: MessageContext, key: str | None, value: bytes, headers: Headers, reason: str) -> None:
        dlq_headers = [(k, v) for k, v in headers if not k.startswith("x-")] + [
            ("x-original-topic", ctx.original_topic.encode()),
            ("x-attempt", str(ctx.attempt).encode()),
            ("x-error", reason[:1000].encode()),
            ("x-failed-at", datetime.now(UTC).isoformat().encode()),
            ("x-consumer-group", self.group_id.encode()),
        ]
        self._publish(OutgoingMessage(self.dlq_topic, key or "", value, dlq_headers), ctx)

    def _publish(self, message: OutgoingMessage, ctx: MessageContext) -> None:
        if ctx.forward is not None:
            ctx.forward(message)  # raises on failure → the offset is not committed / hata → ofset commit edilmez
            return
        [result] = self.producer.publish_batch([message])
        if result is not None:
            # Do not commit the offset: the original message will be re-consumed.
            raise result


class KafkaConsumerRunner:
    """Blocking poll loop around :class:`MessageProcessor` (confluent-kafka).

    Graceful shutdown: SIGTERM/SIGINT finish the in-flight message, commit, close.
    """

    def __init__(
        self,
        *,
        bootstrap_servers: str,
        group_id: str,
        topics: list[str],
        processor: MessageProcessor,
        poll_timeout: float = 1.0,
        extra_config: dict[str, Any] | None = None,
        batch_size: int = 1,
        batch_transaction: Callable[[], Any] | None = None,
    ) -> None:
        from confluent_kafka import Consumer

        config: dict[str, Any] = {
            "bootstrap.servers": bootstrap_servers,
            "group.id": group_id,
            "enable.auto.commit": False,
            # Offsets are committed explicitly after the DB commit; never let a consumed-but-rolled-back message's
            # offset be stored and flushed by the final commit. / Geri alınan mesajın ofseti asla saklanmaz.
            "enable.auto.offset.store": False,
            "auto.offset.reset": "earliest",
            # Never read messages of open or aborted producer transactions (outbox batches, retry/DLQ moves).
            # Açık veya iptal edilmiş üretici transaction'larının mesajları asla okunmaz.
            "isolation.level": "read_committed",
            # "range" splits *every topic* evenly across the replicas of a group (6 partitions / 3 workers = 2 each).
            # cooperative-sticky only balances the total count, which left a hot topic entirely on one replica.
            # "range" her topic'i grup kopyalarına eşit böler; cooperative-sticky yalnızca toplam sayıyı dengeler.
            "partition.assignment.strategy": os.getenv("KAFKA_PARTITION_ASSIGNMENT", "range"),
            "session.timeout.ms": 30000,
            "max.poll.interval.ms": 300000,
            "topic.metadata.refresh.interval.ms": 15000,
            # Transactions leave a commit marker after every batch; it takes an offset but is never delivered. At
            # the end of a partition we commit the end offset, so the group's lag returns to 0 (see _at_end).
            # Her transaction bir commit işaretçisi bırakır; ofset harcar ama teslim edilmez. Bölüm sonunda bitiş
            # ofseti commit edilir, böylece grup gecikmesi 0'a döner.
            "enable.partition.eof": True,
        }
        config.update(extra_config or {})
        self._consumer = Consumer(config)
        self.topics = sorted(set(topics + [processor.retry_topic]))
        self.processor = processor
        self.poll_timeout = poll_timeout
        # Batch mode: up to ``batch_size`` messages are handled inside ONE outer transaction (e.g. Django's
        # ``transaction.atomic`` – every handler's own atomic block becomes a savepoint), so N messages cost one
        # commit/fsync instead of N. A failing message still rolls back only its savepoint and goes to the retry
        # topic. Use it for projections, not for handlers that hold financial row locks.
        # Toplu mod: en fazla ``batch_size`` mesaj TEK dış işlemde işlenir (her handler'ın bloğu savepoint olur);
        # N mesaj için tek commit. Finansal satır kilidi tutan handler'lar için değil, projeksiyonlar için.
        self.batch_size = max(1, batch_size)
        self.batch_transaction = batch_transaction
        self._paused: dict[tuple[str, int], float] = {}
        self._done: dict[tuple[str, int], int] = {}  # next offset to commit per partition (after DB commit)
        # Partitions rewound after a failure: their EOF events are ignored until a message is processed again, so a
        # stale end-of-partition can never commit past the message that failed.
        # Hatadan sonra geri sarılan partition'lar: yeniden işlenene kadar EOF olayları yok sayılır.
        self._rewound: set[tuple[str, int]] = set()
        # Single-message mode + transactional producer → retry/DLQ moves commit their offset atomically. Not in batch
        # mode: a batch's offsets may only be committed after its DB transaction.
        # Tekli mod + transaction'lı üretici → retry/DLQ taşıması ofsetini atomik commit eder (toplu modda değil).
        self.atomic_forward = bool(getattr(processor.producer, "transactional", False)) and not (
            self.batch_size > 1 and batch_transaction is not None
        )
        self.stop_event = threading.Event()

    def install_signal_handlers(self) -> None:
        if threading.current_thread() is threading.main_thread():
            for sig in (signal.SIGTERM, signal.SIGINT):
                signal.signal(sig, lambda *_: self.stop_event.set())

    def run(self) -> None:
        from confluent_kafka import KafkaException, TopicPartition

        self._wait_for_topics()
        self._consumer.subscribe(self.topics, on_revoke=self._forget_revoked)
        log.info("consumer_started", group=self.processor.group_id, topics=self.topics, batch_size=self.batch_size)
        if self.batch_size > 1 and self.batch_transaction is not None:
            self._run_batches(TopicPartition, KafkaException)
            return
        try:
            while not self.stop_event.is_set():
                self._resume_due(TopicPartition)
                msg = self._consumer.poll(self.poll_timeout)
                if msg is None:
                    continue
                if msg.error():
                    if not self._at_end(msg, TopicPartition):
                        log.warning("consumer_error", error=str(msg.error()))
                    continue
                headers = msg.headers() or []
                if msg.topic() == self.processor.retry_topic:
                    not_before = float(_header(headers, "x-not-before") or 0)
                    if not_before > time.time():
                        tp = TopicPartition(msg.topic(), msg.partition(), msg.offset())
                        self._consumer.pause([tp])
                        self._consumer.seek(tp)
                        self._paused[(msg.topic(), msg.partition())] = not_before
                        continue
                try:
                    key = msg.key().decode() if msg.key() else None
                    forwarded: list[bool] = []
                    forward = self._forward_with_offset(msg, TopicPartition, forwarded) if self.atomic_forward else None
                    self.processor.process(msg.topic(), key, msg.value(), headers, msg.partition(), msg.offset(),
                                           forward=forward)
                    # Async commit after the handler's DB commit: still at-least-once (a lost commit only means a
                    # redelivery that the idempotent handler skips) but no broker round trip per message.
                    # DB commit sonrası asenkron ofset: yine en az bir kez; mesaj başına broker gidiş-dönüşü yok.
                    if not forwarded:  # a retry/DLQ move already committed the offset in its transaction
                        self._consumer.commit(message=msg, asynchronous=True)
                    self._done[(msg.topic(), msg.partition())] = msg.offset() + 1
                    self._rewound.discard((msg.topic(), msg.partition()))
                except (KafkaException, Exception) as exc:
                    # Retry/DLQ publish failed: rewind so the message is re-processed later.
                    log.error("consumer_processing_error", error=str(exc), topic=msg.topic())
                    tp = TopicPartition(msg.topic(), msg.partition(), msg.offset())
                    self._rewound.add((msg.topic(), msg.partition()))
                    self._consumer.seek(tp)
                    time.sleep(1.0)
        finally:
            log.info("consumer_stopping", group=self.processor.group_id)
            try:
                self._commit_done_sync()
                self._consumer.close()
            finally:
                self.processor.producer.close()

    def _wait_for_topics(self, give_up_after: float = 600.0) -> None:
        """Subscribe only once every topic exists.

        On Kubernetes, Strimzi creates KafkaTopic resources asynchronously. Consumers that subscribed before their
        topics existed were seen never to join their group (no error, no assignment) until they were restarted.
        Compose hid this because ``kafka-init`` runs first. Giving up raises, so the worker's consumer loop restarts.

        Yalnızca tüm topic'ler var olduğunda abone olunur: Strimzi topic'leri eşzamansız oluşturur; topic'leri
        oluşmadan abone olan tüketicilerin gruba hiç katılmadığı görüldü (yeniden başlatılana kadar)."""
        list_topics = getattr(self._consumer, "list_topics", None)
        if list_topics is None:  # test doubles / test araçları
            return
        started = last_log = time.monotonic()
        while not self.stop_event.is_set():
            try:
                metadata = list_topics(timeout=10)
                missing = [t for t in self.topics
                           if t not in metadata.topics or metadata.topics[t].error is not None]
            except Exception as exc:  # broker not reachable yet / broker henüz erişilemez
                missing = [f"(metadata: {str(exc)[:120]})"]
            if not missing:
                return
            now = time.monotonic()
            if now - last_log >= 30:
                log.warning("consumer_waiting_for_topics", group=self.processor.group_id, missing=missing)
                last_log = now
            if now - started > give_up_after:
                raise RuntimeError(f"topics still missing after {give_up_after:.0f}s: {missing}")
            self.stop_event.wait(3)

    def _forward_with_offset(
        self, msg: Any, topic_partition_cls: Any, forwarded: list[bool]
    ) -> Callable[[OutgoingMessage], None]:
        """Forward to retry/DLQ and commit ``msg``'s offset in one transaction (read-process-write).

        Retry/DLQ'ya iletme ve ``msg`` ofsetinin commit'i tek transaction'da (read-process-write)."""

        def forward(out: OutgoingMessage) -> None:
            # Earlier async commits must land first, or one could move the group offset back behind this one.
            # Önceki asenkron commit'ler önce yerleşmeli; yoksa grup ofsetini bunun gerisine çekebilirler.
            self._commit_done_sync()
            [result] = self.processor.producer.publish_transaction(  # type: ignore[attr-defined]
                [out],
                offsets=[topic_partition_cls(msg.topic(), msg.partition(), msg.offset() + 1)],
                group_metadata=self._consumer.consumer_group_metadata(),
            )
            if result is not None:
                raise result
            forwarded.append(True)

        return forward

    def _at_end(self, msg: Any, topic_partition_cls: Any) -> bool:
        """Handle a partition-EOF event: every message before ``msg.offset()`` was delivered and processed, so the
        end offset (past trailing transaction markers) can be committed. Returns False for other errors.

        Bölüm sonu olayı: ``msg.offset()`` öncesindeki her mesaj teslim edilip işlendi; bitiş ofseti (sondaki
        transaction işaretçilerinin ötesi) commit edilebilir. Başka hatalar için False döner."""
        if not _is_partition_eof(msg):
            return False
        tp_key = (msg.topic(), msg.partition())
        end = msg.offset()
        if (tp_key in self._paused or tp_key in self._rewound or end is None or end < 0
                or end <= self._done.get(tp_key, -1)):
            return True
        self._consumer.commit(offsets=[topic_partition_cls(tp_key[0], tp_key[1], end)], asynchronous=True)
        self._done[tp_key] = end
        return True

    def _forget_revoked(self, _consumer: Any, partitions: list[Any]) -> None:
        """Never commit offsets of partitions another replica now owns. / Başka kopyaya geçen partition unutulur."""
        for tp in partitions:
            self._done.pop((tp.topic, tp.partition), None)
            self._rewound.discard((tp.topic, tp.partition))

    def _commit_done_sync(self) -> None:
        """Synchronously commit the last processed offsets on shutdown (async commits may still be in flight).

        Kapanışta son işlenen ofsetleri senkron commit eder (asenkron commit'ler henüz gönderilmemiş olabilir)."""
        if not self._done:
            return
        from confluent_kafka import TopicPartition

        try:
            self._consumer.commit(
                offsets=[TopicPartition(t, p, o) for (t, p), o in self._done.items()], asynchronous=False
            )
        except Exception as exc:  # the broker may already be gone; at-least-once covers it
            log.warning("consumer_final_commit_failed", error=str(exc))

    def _run_batches(self, topic_partition_cls: Any, kafka_exception: type[Exception]) -> None:
        assert self.batch_transaction is not None
        try:
            while not self.stop_event.is_set():
                self._resume_due(topic_partition_cls)
                msgs = self._consumer.consume(num_messages=self.batch_size, timeout=self.poll_timeout)
                if not msgs:
                    continue
                batch = []
                held: set[tuple[str, int]] = set()  # partitions rewound because a retry is not due yet
                ends = []  # partition-EOF events: committed after the batch (only if it succeeds)
                for msg in msgs:
                    if msg.error():
                        if _is_partition_eof(msg):
                            ends.append(msg)
                        else:
                            log.warning("consumer_error", error=str(msg.error()))
                        continue
                    tp_key = (msg.topic(), msg.partition())
                    if tp_key in held:
                        continue  # later offsets of a paused partition are re-read after the pause
                    if msg.topic() == self.processor.retry_topic:
                        not_before = float(_header(msg.headers() or [], "x-not-before") or 0)
                        if not_before > time.time():
                            tp = topic_partition_cls(msg.topic(), msg.partition(), msg.offset())
                            self._consumer.pause([tp])
                            self._consumer.seek(tp)
                            self._paused[tp_key] = not_before
                            held.add(tp_key)
                            continue
                    batch.append(msg)
                if not batch:
                    for end in ends:
                        if (end.topic(), end.partition()) not in held:
                            self._at_end(end, topic_partition_cls)
                    continue
                try:
                    with self.batch_transaction():
                        for msg in batch:
                            key = msg.key().decode() if msg.key() else None
                            self.processor.process(msg.topic(), key, msg.value(), msg.headers() or [],
                                                   msg.partition(), msg.offset())
                    # Offsets only after the batch transaction committed (still at-least-once).
                    # Ofsetler yalnızca toplu işlem commit edildikten sonra (yine en az bir kez).
                    last: dict[tuple[str, int], int] = {}
                    for msg in batch:
                        last[(msg.topic(), msg.partition())] = msg.offset() + 1
                    self._consumer.commit(
                        offsets=[topic_partition_cls(t, p, o) for (t, p), o in last.items()], asynchronous=True
                    )
                    self._done.update(last)
                    self._rewound.difference_update(last)
                    for end in ends:
                        if (end.topic(), end.partition()) not in held:
                            self._at_end(end, topic_partition_cls)
                except (kafka_exception, Exception) as exc:
                    # The whole batch is rolled back: rewind every partition to its first message of the batch.
                    # Tüm parti geri alındı: her partition partinin ilk mesajına geri sarılır.
                    log.error("consumer_batch_error", error=str(exc), size=len(batch))
                    first: dict[tuple[str, int], int] = {}
                    for msg in batch:
                        first.setdefault((msg.topic(), msg.partition()), msg.offset())
                    self._rewound.update(first)
                    for (t, p), o in first.items():
                        self._consumer.seek(topic_partition_cls(t, p, o))
                    time.sleep(1.0)
        finally:
            log.info("consumer_stopping", group=self.processor.group_id)
            try:
                self._commit_done_sync()
                self._consumer.close()
            finally:
                self.processor.producer.close()

    def _resume_due(self, topic_partition_cls: Any) -> None:
        if not self._paused:
            return
        now = time.time()
        due = [k for k, t in self._paused.items() if t <= now]
        if due:
            self._consumer.resume([topic_partition_cls(t, p) for t, p in due])
            for k in due:
                self._paused.pop(k, None)


class InMemoryBus:
    """Synchronous in-process bus for tests: routes produced messages to processors.

    Testler için senkron, süreç içi mesaj yolu.
    """

    def __init__(self) -> None:
        self.processors: list[tuple[MessageProcessor, set[str]]] = []

    def register(self, processor: MessageProcessor, topics: list[str]) -> None:
        self.processors.append((processor, set(topics) | {processor.retry_topic}))

    def deliver(self, messages: list[OutgoingMessage], *, ignore_not_before: bool = True) -> dict[str, int]:
        """Deliver messages (and any messages produced while handling them) until quiescent."""
        stats: dict[str, int] = {}
        queue = list(messages)
        while queue:
            m = queue.pop(0)
            for processor, topics in self.processors:
                if m.topic not in topics:
                    continue
                producer = processor.producer
                before = len(getattr(producer, "messages", []))
                outcome = processor.process(m.topic, m.key, m.value, m.headers)
                stats[outcome] = stats.get(outcome, 0) + 1
                produced = getattr(producer, "messages", [])[before:]
                queue.extend(x for x in produced if x.topic.startswith("retry.") and ignore_not_before)
        return stats
