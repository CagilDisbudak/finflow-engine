"""Worker process: ``notification.requested`` consumer + outbox relay (``python -m notification_service.worker``).

Worker süreci: ``notification.requested`` tüketicisi + outbox relay.
"""

from __future__ import annotations

from finflow_common.chaos import Chaos
from finflow_common.logging import configure_logging
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop
from notification_service import CHAOS_NAME, SERVICE_NAME
from notification_service.config import get_settings
from notification_service.consumers import TOPICS, NotificationConsumers
from notification_service.db import SessionLocal, messaging


def main() -> None:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    chaos = Chaos(CHAOS_NAME, settings.redis_url)
    consumers = NotificationConsumers(SessionLocal, messaging, chaos=chaos)

    def runner_factory() -> KafkaConsumerRunner:
        processor = MessageProcessor(
            service=SERVICE_NAME,
            group_id=SERVICE_NAME,
            handlers=consumers.handlers(),
            producer=KafkaProducer(settings.kafka_bootstrap_servers, f"{SERVICE_NAME}-consumer", SERVICE_NAME),
            max_retries=settings.kafka_max_retries,
        )
        return KafkaConsumerRunner(
            bootstrap_servers=settings.kafka_bootstrap_servers,
            group_id=SERVICE_NAME,
            topics=TOPICS,
            processor=processor,
        )

    relay = OutboxRelay(
        SessionLocal,
        messaging,
        KafkaProducer(settings.kafka_bootstrap_servers, f"{SERVICE_NAME}-relay", SERVICE_NAME),
        chaos=chaos,
    )
    worker = Worker(SERVICE_NAME)
    worker.add("consumer", consumer_loop(runner_factory))
    worker.add("outbox-relay", relay.run_forever)
    worker.run()


if __name__ == "__main__":  # pragma: no cover
    main()
