"""Worker process wiring: ``account.commands`` consumer + transactional outbox relay.

Worker süreci: ``account.commands`` tüketicisi + transactional outbox relay.
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.db import close_old_connections
from finflow_common.chaos import Chaos
from finflow_common.events.catalog import ACCOUNT_COMMANDS
from finflow_common.messaging.consumer import KafkaConsumerRunner, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer, Producer
from finflow_common.outbox.django_app.services import DjangoOutboxRelay
from finflow_common.worker import Worker, consumer_loop

from accounts.consumers import build_handlers
from accounts.services.common import SERVICE

ProducerFactory = Callable[[str], Producer]


class ConnectionSafeOutboxRelay(DjangoOutboxRelay):
    """Relay that recycles stale DB connections between batches (long-running thread).

    Uzun süre çalışan thread'de bayat veritabanı bağlantılarını yenileyen relay.
    """

    def run_once(self) -> int:
        close_old_connections()
        return super().run_once()


def kafka_producer_factory(client_id: str) -> Producer:
    return KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=client_id, service=SERVICE)


def build_processor(producer: Producer, chaos: Chaos | None) -> MessageProcessor:
    return MessageProcessor(
        service=SERVICE,
        group_id=settings.CONSUMER_GROUP,
        handlers=build_handlers(chaos, manage_connections=True),
        producer=producer,
        max_retries=settings.KAFKA_MAX_RETRIES,
    )


def build_worker(producer_factory: ProducerFactory | None = None, chaos: Chaos | None = None) -> Worker:
    """Assemble the worker loops (not started). / Worker döngülerini kurar (başlatmaz)."""
    make_producer = producer_factory or kafka_producer_factory
    chaos = chaos if chaos is not None else Chaos("account", settings.REDIS_URL)

    def runner_factory() -> KafkaConsumerRunner:
        return KafkaConsumerRunner(
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=settings.CONSUMER_GROUP,
            topics=[ACCOUNT_COMMANDS],
            processor=build_processor(make_producer(f"{SERVICE}-consumer"), chaos),
        )

    relay = ConnectionSafeOutboxRelay(make_producer(f"{SERVICE}-outbox"), SERVICE, chaos=chaos)
    worker = Worker(SERVICE)
    worker.add("account-commands-consumer", consumer_loop(runner_factory))
    worker.add("outbox-relay", relay.run_forever)
    return worker
