"""Worker process: Kafka consumers + transactional outbox relay (``python -m payment_service.worker``).

Worker süreci: Kafka tüketicileri + transactional outbox relay.
SIGTERM finishes the in-flight message, commits its offset and flushes the producer.
SIGTERM, işlenen mesajı bitirir, ofseti işler ve üreticiyi boşaltır.
"""

from __future__ import annotations

from collections.abc import Callable

from finflow_common.chaos import Chaos
from finflow_common.logging import configure_logging, get_logger
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer, Producer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop
from payment_service import CHAOS_NAME, SERVICE_NAME
from payment_service.config import Settings, get_settings
from payment_service.consumers import TOPICS, build_handlers
from payment_service.db import CONSUMER, SessionLocal, messaging

log = get_logger(__name__)


def build_processor(producer: Producer, settings: Settings, chaos: Chaos | None = None) -> MessageProcessor:
    """Broker-agnostic processor (also used by tests with an in-memory producer)."""
    return MessageProcessor(service=SERVICE_NAME, group_id=CONSUMER,
                            handlers=build_handlers(SessionLocal, messaging, chaos),
                            producer=producer, max_retries=settings.kafka_max_retries)


def build_worker(settings: Settings | None = None,
                 producer_factory: Callable[[str], Producer] | None = None) -> Worker:
    settings = settings or get_settings()
    chaos = Chaos(CHAOS_NAME, redis_url=settings.redis_url)

    def make_producer(client_id: str) -> Producer:
        if producer_factory is not None:
            return producer_factory(client_id)
        return KafkaProducer(settings.kafka_bootstrap_servers, client_id=client_id, service=SERVICE_NAME)

    def runner_factory() -> KafkaConsumerRunner:
        processor = build_processor(make_producer(f"{SERVICE_NAME}-consumer"), settings, chaos)
        return KafkaConsumerRunner(bootstrap_servers=settings.kafka_bootstrap_servers, group_id=CONSUMER,
                                   topics=list(TOPICS), processor=processor)

    relay = OutboxRelay(SessionLocal, messaging, make_producer(f"{SERVICE_NAME}-relay"), chaos=chaos)
    worker = Worker("payment-worker")
    worker.add("kafka-consumer", consumer_loop(runner_factory))
    worker.add("outbox-relay", relay.run_forever)
    return worker


def main() -> None:  # pragma: no cover - process entry point
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    build_worker(settings).run(metrics_port=settings.metrics_port)


if __name__ == "__main__":  # pragma: no cover
    main()
