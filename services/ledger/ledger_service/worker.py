"""Worker process: Kafka consumers (``account.created``, ``ledger.commands``) + outbox relay.

Worker süreci: Kafka tüketicileri ve outbox relay. Run with / Çalıştırma: ``python -m ledger_service.worker``.
"""

from __future__ import annotations

import threading
from collections.abc import Callable

from finflow_common.chaos import Chaos
from finflow_common.logging import configure_logging, get_logger
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer, Producer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop

from ledger_service import CHAOS_NAME, SERVICE_NAME
from ledger_service.config import Settings, get_settings
from ledger_service.consumers import TOPICS, LedgerConsumers
from ledger_service.db import SessionLocal, messaging

log = get_logger(__name__)

ProducerFactory = Callable[[str], Producer]


def _kafka_producer_factory(settings: Settings) -> ProducerFactory:
    def _make(client_id: str) -> Producer:
        return KafkaProducer(settings.kafka_bootstrap_servers, client_id=client_id, service=SERVICE_NAME)

    return _make


def build_processor(settings: Settings, producer: Producer, chaos: Chaos) -> MessageProcessor:
    consumers = LedgerConsumers(SessionLocal, chaos=chaos,
                                unknown_account_max_attempts=settings.unknown_account_max_attempts)
    return MessageProcessor(service=SERVICE_NAME, group_id=SERVICE_NAME, handlers=consumers.handlers(),
                            producer=producer, max_retries=settings.kafka_max_retries)


def build_worker(settings: Settings | None = None, producer_factory: ProducerFactory | None = None) -> Worker:
    """Assemble the worker loops (nothing connects until :meth:`Worker.run`). / Worker döngülerini kurar."""
    settings = settings or get_settings()
    make_producer = producer_factory or _kafka_producer_factory(settings)
    chaos = Chaos(CHAOS_NAME, settings.redis_url)
    worker = Worker(SERVICE_NAME)

    def runner_factory() -> KafkaConsumerRunner:
        processor = build_processor(settings, make_producer(f"{SERVICE_NAME}-consumer"), chaos)
        return KafkaConsumerRunner(bootstrap_servers=settings.kafka_bootstrap_servers, group_id=SERVICE_NAME,
                                   topics=list(TOPICS), processor=processor)

    worker.add("consumer", consumer_loop(runner_factory))
    relay = OutboxRelay(SessionLocal, messaging, make_producer(f"{SERVICE_NAME}-outbox"),
                        batch_size=settings.outbox_batch_size, chaos=chaos)
    worker.add("outbox-relay", lambda stop: relay.run_forever(stop, interval=settings.outbox_poll_interval))
    if settings.fx_revaluation_interval_seconds > 0:
        worker.add("fx-revaluation", lambda stop: _revaluation_loop(stop, settings.fx_revaluation_interval_seconds))
    return worker


def _revaluation_loop(stop: threading.Event, interval: int) -> None:
    """Periodic FX revaluation (rates from the payment service). / Periyodik kur değerlemesi."""
    from ledger_service.api.fx import fetch_rates
    from ledger_service.services.fx_revaluation import scheduled_run

    while not stop.wait(interval):
        try:
            run = scheduled_run(SessionLocal, fetch_rates)
            if run is not None:
                log.info("fx_revaluation_scheduled", reference=run.reference, delta=str(run.delta))
        except Exception as exc:  # noqa: BLE001 - keep the loop alive (payment service may be down)
            log.warning("fx_revaluation_skipped", error=str(exc)[:200])


def main() -> None:  # pragma: no cover - process entrypoint
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    log.info("ledger_worker_starting", topics=TOPICS)
    build_worker(settings).run(settings.metrics_port)


if __name__ == "__main__":  # pragma: no cover
    main()
