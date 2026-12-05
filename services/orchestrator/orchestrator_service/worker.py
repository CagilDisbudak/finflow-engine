"""Worker process: Kafka consumers + saga recovery loop + outbox relay (``python -m orchestrator_service.worker``).

Worker süreci: Kafka tüketicileri + saga kurtarma döngüsü + outbox relay.
"""

from __future__ import annotations

from collections.abc import Callable

from finflow_common.chaos import Chaos
from finflow_common.logging import configure_logging
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer, Producer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop
from sqlalchemy.orm import Session, sessionmaker

from orchestrator_service.config import OrchestratorSettings, get_settings
from orchestrator_service.consumers import CONSUMED_TOPICS, CONSUMER, build_handlers
from orchestrator_service.db import SessionLocal, messaging
from orchestrator_service.services.recovery import RecoveryService
from orchestrator_service.services.saga_service import SagaService

ProducerFactory = Callable[[str], Producer]


def build_worker(settings: OrchestratorSettings | None = None, *,
                 session_factory: sessionmaker[Session] | None = None,
                 producer_factory: ProducerFactory | None = None) -> Worker:
    settings = settings or get_settings()
    factory = session_factory or SessionLocal
    chaos = Chaos("orchestrator", settings.redis_url)

    def make_producer(client_id: str) -> Producer:
        if producer_factory is not None:
            return producer_factory(client_id)
        return KafkaProducer(settings.kafka_bootstrap_servers, client_id=client_id, service=CONSUMER)

    saga_service = SagaService(settings)
    handlers = build_handlers(saga_service, factory, chaos)

    def runner_factory() -> KafkaConsumerRunner:
        processor = MessageProcessor(service=CONSUMER, group_id=CONSUMER, handlers=handlers,
                                     producer=make_producer("orchestrator-consumer"),
                                     max_retries=settings.kafka_max_retries)
        return KafkaConsumerRunner(bootstrap_servers=settings.kafka_bootstrap_servers, group_id=CONSUMER,
                                   topics=CONSUMED_TOPICS, processor=processor)

    recovery = RecoveryService(saga_service, factory)
    relay = OutboxRelay(factory, messaging, make_producer("orchestrator-outbox"), chaos=chaos)

    worker = Worker("orchestrator-worker")
    worker.add("consumer", consumer_loop(runner_factory))
    worker.add("saga-recovery", recovery.run_forever)
    worker.add("outbox-relay", relay.run_forever)
    return worker


def main() -> None:  # pragma: no cover - process entry point
    settings = get_settings()
    configure_logging(settings.service_name, settings.log_level)
    configure_tracing(settings.service_name)
    build_worker(settings).run()


if __name__ == "__main__":  # pragma: no cover
    main()
