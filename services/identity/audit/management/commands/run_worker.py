"""Identity worker: ``audit.recorded`` consumer + outbox relay. / Identity worker: tüketici + outbox relay.

Usage / Kullanım: ``python manage.py run_worker`` (entrypoint role ``worker``). Graceful shutdown on SIGTERM.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import Handler, KafkaConsumerRunner, MessageContext, MessageProcessor
from finflow_common.messaging.producer import KafkaProducer
from finflow_common.outbox.django_app.services import DjangoOutboxRelay
from finflow_common.tracing import configure_tracing
from finflow_common.worker import Worker, consumer_loop

from audit.consumers import AUDIT_TOPICS, get_chaos, handlers

log = get_logger(__name__)


def with_fresh_connection(handler: Handler) -> Handler:
    """Drop broken/stale DB connections before each message (long-running thread). / Bayat bağlantıları kapat."""

    def _wrapped(envelope: EventEnvelope, ctx: MessageContext) -> None:
        close_old_connections()
        handler(envelope, ctx)

    return _wrapped


def build_processor() -> MessageProcessor:
    service = settings.SERVICE_NAME
    return MessageProcessor(
        service=service,
        group_id=settings.CONSUMER_GROUP,
        handlers={name: with_fresh_connection(h) for name, h in handlers().items()},
        producer=KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=f"{service}-consumer", service=service),
        max_retries=settings.KAFKA_MAX_RETRIES,
    )


def build_consumer_runner() -> KafkaConsumerRunner:
    return KafkaConsumerRunner(
        bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
        group_id=settings.CONSUMER_GROUP,
        topics=list(AUDIT_TOPICS),
        processor=build_processor(),
    )


def relay_loop(relay: DjangoOutboxRelay, interval: float = 0.25,
               recycle_connections: Callable[[], None] = close_old_connections) -> Any:
    """Outbox relay loop that also recycles DB connections. / Bağlantıları da yenileyen relay döngüsü."""

    def _loop(stop_event: threading.Event) -> None:
        log.info("outbox_relay_started", service=relay.service)
        while not stop_event.is_set():
            recycle_connections()
            try:
                published = relay.run_once()
            except Exception as exc:
                log.error("outbox_relay_error", error=str(exc))
                published = 0
                stop_event.wait(2)
            if published == 0:
                stop_event.wait(interval)

    return _loop


class Command(BaseCommand):
    help = "Run the identity worker (audit.recorded consumer + transactional outbox relay)."

    def handle(self, *args: Any, **options: Any) -> None:
        service = settings.SERVICE_NAME
        configure_tracing(service)
        relay = DjangoOutboxRelay(
            KafkaProducer(settings.KAFKA_BOOTSTRAP_SERVERS, client_id=f"{service}-outbox", service=service),
            service,
            chaos=get_chaos(),
        )
        worker = Worker(f"{service}-worker")
        worker.add("audit-consumer", consumer_loop(build_consumer_runner))
        worker.add("outbox-relay", relay_loop(relay))
        worker.run()
