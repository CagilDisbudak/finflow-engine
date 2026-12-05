"""Worker process (``python -m fraud_service.worker``): Kafka consumers + outbox relay.

Worker süreci: Kafka tüketicileri + outbox relay. Metrics on ``METRICS_PORT`` (default 9100).
"""

from __future__ import annotations

from finflow_common.chaos import Chaos
from finflow_common.logging import configure_logging, get_logger
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop
from fraud_service import CHAOS_NAME, SERVICE_NAME
from fraud_service.config import get_settings
from fraud_service.consumers import TOPICS, FraudConsumers
from fraud_service.db import SessionLocal, messaging
from fraud_service.ml.model import get_default_model

log = get_logger(__name__)


def build_worker() -> Worker:
    settings = get_settings()
    chaos = Chaos(CHAOS_NAME, settings.redis_url)
    model = get_default_model()
    log.info("fraud_worker_model", version=model.version if model else "rules-only", educational=True)
    consumers = FraudConsumers(SessionLocal, chaos=chaos, model_provider=get_default_model)

    def runner_factory() -> KafkaConsumerRunner:
        processor = MessageProcessor(
            service=SERVICE_NAME, group_id=SERVICE_NAME, handlers=consumers.handlers(),
            producer=KafkaProducer(settings.kafka_bootstrap_servers, f"{SERVICE_NAME}-consumer", SERVICE_NAME),
            max_retries=settings.kafka_max_retries,
        )
        return KafkaConsumerRunner(bootstrap_servers=settings.kafka_bootstrap_servers, group_id=SERVICE_NAME,
                                   topics=TOPICS, processor=processor)

    relay = OutboxRelay(SessionLocal, messaging,
                        KafkaProducer(settings.kafka_bootstrap_servers, f"{SERVICE_NAME}-relay", SERVICE_NAME),
                        chaos=chaos)
    worker = Worker(SERVICE_NAME)
    worker.add("consumer", consumer_loop(runner_factory))
    worker.add("outbox-relay", relay.run_forever)
    return worker


def main() -> None:
    settings = get_settings()
    configure_logging(SERVICE_NAME, settings.log_level)
    configure_tracing(SERVICE_NAME)
    build_worker().run()


if __name__ == "__main__":
    main()
