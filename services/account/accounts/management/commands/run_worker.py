"""``python manage.py run_worker`` – Kafka consumer + outbox relay with graceful shutdown.

Kafka tüketicisi + outbox relay'i çalıştırır; SIGTERM ile zarif kapanır.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand
from finflow_common.logging import configure_logging
from finflow_common.tracing import configure_tracing

from accounts.worker import build_worker


class Command(BaseCommand):
    help = "Run the account-service Kafka consumer and outbox relay. / Kafka tüketicisi ve outbox relay."

    def handle(self, *args: Any, **options: Any) -> None:
        configure_logging(settings.SERVICE_NAME)
        configure_tracing(settings.SERVICE_NAME)
        build_worker().run(metrics_port=settings.METRICS_PORT)
