"""``python manage.py run_worker`` – Kafka consumer (all topics + DLQs) and outbox relay.

Kafka tüketicisi (tüm topic'ler + DLQ'lar) ve outbox relay'i çalıştırır.
"""

from __future__ import annotations

import contextlib
import threading
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import connection, transaction

from finflow_common.chaos import Chaos
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import KafkaConsumerRunner
from finflow_common.messaging.producer import KafkaProducer
from finflow_common.outbox.django_app.services import DjangoOutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop

from events.consumers import build_processor, recycle_connections, subscribed_topics

log = get_logger(__name__)


@contextlib.contextmanager
def batch_transaction() -> Any:
    """One transaction per batch; every event's own ``atomic`` block becomes a savepoint.

    Parti başına tek işlem; her olayın kendi ``atomic`` bloğu savepoint olur (N olay → tek commit).
    """
    recycle_connections()
    with transaction.atomic():
        yield


def make_consumer_runner() -> KafkaConsumerRunner:
    producer = KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=f"{settings.SERVICE_NAME}-consumer",
                             service=settings.SERVICE_NAME)
    return KafkaConsumerRunner(
        bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
        group_id=settings.CONSUMER_GROUP,
        topics=subscribed_topics(),
        processor=build_processor(producer),
        batch_size=settings.CONSUMER_BATCH_SIZE,
        batch_transaction=batch_transaction,
    )


def relay_loop(stop_event: threading.Event, interval: float = 0.25) -> None:
    """Outbox relay loop that also recycles broken DB connections. / Bozuk DB bağlantılarını da yeniler."""
    producer = KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=f"{settings.SERVICE_NAME}-relay",
                             service=settings.SERVICE_NAME)
    relay = DjangoOutboxRelay(producer, settings.SERVICE_NAME,
                              chaos=Chaos(settings.SERVICE_SHORT_NAME, redis_url=settings.REDIS_URL))
    log.info("outbox_relay_started", service=settings.SERVICE_NAME)
    try:
        while not stop_event.is_set():
            recycle_connections()
            try:
                published = relay.run_once()
            except Exception as exc:  # noqa: BLE001 - keep relaying after transient failures
                log.error("outbox_relay_error", error=str(exc))
                published = 0
                stop_event.wait(2)
            if published == 0:
                stop_event.wait(interval)
    finally:
        producer.close()
        if not connection.in_atomic_block:
            connection.close()


class Command(BaseCommand):
    help = "Run Kafka consumers and the outbox relay. / Kafka tüketicilerini ve outbox relay'i çalıştırır."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("--no-consumer", action="store_true", help="Do not start the Kafka consumer")
        parser.add_argument("--no-relay", action="store_true", help="Do not start the outbox relay")

    def handle(self, *args: Any, **options: Any) -> None:
        configure_tracing(settings.SERVICE_NAME)
        worker = Worker("reporting-worker")
        if not options["no_consumer"]:
            worker.add("kafka-consumer", consumer_loop(make_consumer_runner))
        if not options["no_relay"]:
            worker.add("outbox-relay", relay_loop)
        worker.run()
