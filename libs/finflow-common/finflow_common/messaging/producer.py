"""Kafka producers (real and in-memory). / Kafka üreticileri (gerçek ve bellek içi).

Transactions / Transaction'lar
------------------------------
Every worker-side producer is transactional unless ``KAFKA_TRANSACTIONS=false``:

* the outbox relay publishes a whole batch in ONE Kafka transaction – ``read_committed`` consumers see all of its
  messages or none of them;
* the consumer runtime forwards a failed message to its retry/DLQ topic and commits the consumed offset in the
  same transaction (read-process-write): the message is moved exactly once, never lost and never forwarded twice.

If one message of a transaction fails, the transaction is aborted. That message gets its own error and the others
get :class:`TransactionAborted`, so the relay can retry them at once while only the failing row backs off.

Her worker üreticisi ``KAFKA_TRANSACTIONS=false`` verilmedikçe transaction kullanır: outbox relay bir partiyi TEK
transaction'da yayımlar (``read_committed`` tüketici ya hepsini ya hiçbirini görür); tüketici, başarısız mesajı
retry/DLQ topic'ine iletmeyi ve okunan ofseti aynı transaction'da commit eder (read-process-write). Bir mesaj
başarısız olursa transaction iptal edilir: o mesaj kendi hatasını, diğerleri :class:`TransactionAborted` alır.
"""

from __future__ import annotations

import os
import socket
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.errors import PublishError, TransactionAborted
from finflow_common.metrics import KAFKA_PUBLISHED
from finflow_common.tracing import inject_headers

log = get_logger(__name__)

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


def envelope_message(
    topic: str, envelope: EventEnvelope, ref: object | None = None, key: str | None = None
) -> OutgoingMessage:
    """Kafka message for an envelope: JSON value, metadata + trace + schema-registry headers.

    Zarf için Kafka mesajı: JSON değer, meta veri + iz + şema kaydı başlıkları."""
    from finflow_common.events.registry import schema_headers  # local import keeps the producer import-light

    headers = envelope.kafka_headers() + schema_headers(envelope)
    return OutgoingMessage(topic, key or envelope.key, envelope.to_bytes(), inject_headers(headers), ref)


def kafka_transactions_enabled() -> bool:
    return os.getenv("KAFKA_TRANSACTIONS", "true").strip().lower() not in {"0", "false", "no", "off"}


# transactional.id must be unique among live producers but STABLE across restarts of the same worker: a restarted
# producer with the same id fences its predecessor and aborts the transaction it left open, so read_committed
# consumers are never blocked by a dangling transaction. Hence ``<client_id>-<hostname>`` (+ a suffix only when the
# same process holds several producers with one client id, e.g. in tests).
# transactional.id canlı üreticiler arasında benzersiz, aynı worker'ın yeniden başlatmalarında SABİT olmalı: aynı
# kimlikle açılan üretici öncekini devre dışı bırakır ve yarım kalan transaction'ını iptal eder.
_ACTIVE_IDS: set[str] = set()
_IDS_LOCK = threading.Lock()


def _claim_transactional_id(client_id: str) -> str:
    base = f"{client_id}-{socket.gethostname()}"
    with _IDS_LOCK:
        candidate, n = base, 1
        while candidate in _ACTIVE_IDS:
            n += 1
            candidate = f"{base}-{n}"
        _ACTIVE_IDS.add(candidate)
        return candidate


def _release_transactional_id(transactional_id: str | None) -> None:
    if transactional_id:
        with _IDS_LOCK:
            _ACTIVE_IDS.discard(transactional_id)


class KafkaProducer:
    """Idempotent ``acks=all`` producer built on confluent-kafka, transactional by default.

    Idempotent, ``acks=all``, varsayılan olarak transaction kullanan üretici.
    """

    def __init__(
        self,
        bootstrap_servers: str,
        client_id: str,
        service: str | None = None,
        extra: dict[str, object] | None = None,
        *,
        transactional: bool | None = None,
    ) -> None:
        from confluent_kafka import Producer as _Producer

        self._producer_cls = _Producer
        config: dict[str, object] = {
            "bootstrap.servers": bootstrap_servers,
            "client.id": client_id,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": 5,
            "compression.type": "lz4",
            "message.timeout.ms": 15000,
        }
        self.transactional = kafka_transactions_enabled() if transactional is None else transactional
        self.transactional_id: str | None = None
        if self.transactional:
            self.transactional_id = _claim_transactional_id(client_id)
            config["transactional.id"] = self.transactional_id
            # A transaction left open by a crashed producer blocks read_committed consumers of its partitions
            # until the broker aborts it after this timeout. / Yarım kalan transaction bu sürede iptal edilir.
            config["transaction.timeout.ms"] = 30000
        config.update(extra or {})
        self._config = config
        self._producer = _Producer(config)
        self._ready = False  # init_transactions() is lazy: nothing connects before the first publish
        self._service = service or client_id
        self._lock = threading.Lock()

    # ------------------------------------------------------------------------------------------------- publish
    def publish_batch(self, messages: list[OutgoingMessage], timeout: float = 15.0) -> list[Exception | None]:
        if not messages:
            return []
        if self.transactional:
            return self.publish_transaction(messages, timeout=timeout)
        results: list[Exception | None] = [PublishError("not delivered")] * len(messages)
        with self._lock:
            for i, m in enumerate(messages):
                try:
                    self._produce(m, self._callback(results, i))
                except Exception as exc:
                    results[i] = PublishError(str(exc))
            remaining = self._producer.flush(timeout)
            if remaining:
                for i, r in enumerate(results):
                    if isinstance(r, PublishError) and str(r) == "not delivered":
                        results[i] = PublishError("flush timeout")
        self._count(messages, results)
        return results

    def publish_transaction(
        self,
        messages: list[OutgoingMessage],
        *,
        offsets: list[Any] | None = None,
        group_metadata: Any = None,
        timeout: float = 15.0,
    ) -> list[Exception | None]:
        """Publish ``messages`` atomically; with ``offsets`` also commit those consumer offsets in the transaction.

        Mesajları atomik yayımlar; ``offsets`` verilirse tüketici ofsetleri de aynı transaction'da commit edilir."""
        if not self.transactional:
            raise RuntimeError("producer is not transactional")
        from confluent_kafka import KafkaException

        failures: dict[int, Exception] = {}
        with self._lock:
            try:
                if not self._ready:
                    self._producer.init_transactions(timeout)
                    self._ready = True
                self._producer.begin_transaction()
            except KafkaException as exc:
                self._recover(exc)
                return [PublishError(f"transaction not started: {exc}") for _ in messages]
            for i, m in enumerate(messages):
                try:
                    self._produce(m, self._failure_callback(failures, i))
                except Exception as exc:  # rejected before it reached the broker (e.g. too large)
                    failures[i] = PublishError(str(exc))
                    break
            error: Exception | None = None
            if not failures:
                remaining = self._producer.flush(timeout)  # serves the delivery callbacks
                if remaining:
                    error = PublishError("flush timeout")
            if not failures and error is None:
                try:
                    if offsets:
                        self._producer.send_offsets_to_transaction(offsets, group_metadata, timeout)
                    self._commit(timeout)
                except KafkaException as exc:
                    error = exc
            if failures or error is not None:
                culprits = dict(failures)  # snapshot: purged messages report errors while the abort runs
                self._abort(timeout)
                reason = str(error) if error is not None else "another message of the transaction failed"
                log.warning("kafka_transaction_aborted", reason=reason[:300], size=len(messages),
                            failed=len(culprits))
                return [culprits.get(i) or TransactionAborted(reason) for i in range(len(messages))]
        results: list[Exception | None] = [None] * len(messages)
        self._count(messages, results)
        return results

    def publish(self, topic: str, key: str, value: bytes, headers: Headers | None = None) -> None:
        [result] = self.publish_batch([OutgoingMessage(topic, key, value, headers or [])])
        if result is not None:
            raise result

    def close(self) -> None:
        try:
            self._producer.flush(10)
        finally:
            _release_transactional_id(self.transactional_id)

    # ------------------------------------------------------------------------------------------------ internals
    def _produce(self, m: OutgoingMessage, callback: Callable[[Any, Any], None]) -> None:
        try:
            self._producer.produce(m.topic, key=m.key.encode(), value=m.value, headers=m.headers, on_delivery=callback)
        except BufferError:
            self._producer.poll(0.5)
            self._producer.produce(m.topic, key=m.key.encode(), value=m.value, headers=m.headers, on_delivery=callback)

    @staticmethod
    def _callback(results: list[Exception | None], index: int) -> Callable[[Any, Any], None]:
        def _cb(err: Any, _msg: Any) -> None:
            results[index] = PublishError(str(err)) if err else None

        return _cb

    @staticmethod
    def _failure_callback(failures: dict[int, Exception], index: int) -> Callable[[Any, Any], None]:
        def _cb(err: Any, _msg: Any) -> None:
            if err:
                failures[index] = PublishError(str(err))

        return _cb

    def _commit(self, timeout: float) -> None:
        from confluent_kafka import KafkaException

        try:
            self._producer.commit_transaction(timeout)
        except KafkaException as exc:
            if exc.args and exc.args[0].retriable():
                self._producer.commit_transaction(timeout)  # librdkafka: a retriable commit may be retried
            else:
                raise

    def _abort(self, timeout: float) -> None:
        from confluent_kafka import KafkaException

        try:
            self._producer.abort_transaction(timeout)
        except KafkaException as exc:
            self._recover(exc, force=True)

    def _recover(self, exc: Exception, force: bool = False) -> None:
        """After a fatal error (e.g. fenced) the producer instance is unusable: build a new one.

        Ölümcül hatadan (örn. devre dışı bırakılma) sonra üretici kullanılamaz: yenisi oluşturulur."""
        err = exc.args[0] if exc.args else None
        fatal = bool(getattr(err, "fatal", lambda: False)())
        if fatal or force:
            log.warning("kafka_producer_recreated", error=str(exc)[:300], fatal=fatal)
            self._producer = self._producer_cls(self._config)
            self._ready = False

    def _count(self, messages: list[OutgoingMessage], results: list[Exception | None]) -> None:
        for m, r in zip(messages, results, strict=True):
            if r is None:
                KAFKA_PUBLISHED.labels(self._service, m.topic).inc()


class InMemoryProducer:
    """Test double that records messages and can simulate broker outages and poison messages.

    Mesajları kaydeden; broker kesintisini ve zehirli mesajları simüle edebilen test aracı.

    * ``fail`` – every publish fails (broker outage).
    * ``poison_keys`` / ``poison_refs`` – messages with these keys / caller refs fail. With ``transactional=True``
      the whole batch is then rejected (the others get :class:`TransactionAborted`), like an aborted transaction.
    """

    def __init__(self, transactional: bool = False) -> None:
        self.messages: list[OutgoingMessage] = []
        self.fail = False
        self.transactional = transactional
        self.poison_keys: set[str] = set()
        self.poison_refs: set[object] = set()
        self.committed_offsets: list[Any] = []
        self._lock = threading.Lock()

    def publish_batch(self, messages: list[OutgoingMessage], timeout: float = 15.0) -> list[Exception | None]:
        if self.fail:
            return [PublishError("simulated broker outage") for _ in messages]
        poisoned = [m.key in self.poison_keys or m.ref in self.poison_refs for m in messages]
        if self.transactional and any(poisoned):
            return [PublishError("poison message") if p else TransactionAborted("aborted") for p in poisoned]
        with self._lock:
            self.messages.extend(m for m, p in zip(messages, poisoned, strict=True) if not p)
        return [PublishError("poison message") if p else None for p in poisoned]

    def publish_transaction(
        self, messages: list[OutgoingMessage], *, offsets: list[Any] | None = None, group_metadata: Any = None,
        timeout: float = 15.0,
    ) -> list[Exception | None]:
        results = self.publish_batch(messages, timeout)
        if all(r is None for r in results) and offsets:
            self.committed_offsets.extend(offsets)
        return results

    def publish(self, topic: str, key: str, value: bytes, headers: Headers | None = None) -> None:
        [r] = self.publish_batch([OutgoingMessage(topic, key, value, headers or [])])
        if r is not None:
            raise r

    def close(self) -> None:
        return None

    def envelopes(self, topic: str | None = None) -> list[EventEnvelope]:
        return [EventEnvelope.from_bytes(m.value) for m in self.messages if topic is None or m.topic == topic]
