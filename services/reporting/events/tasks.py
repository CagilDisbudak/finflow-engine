"""Celery tasks for the event log. / Olay günlüğü Celery görevleri."""

from __future__ import annotations

from celery import shared_task
from django.conf import settings

from events.services import purge_event_log as _purge


@shared_task(name="events.tasks.purge_event_log")
def purge_event_log() -> int:
    """Retention purge (EVENT_LOG_RETENTION_DAYS, default 14). / Saklama süresi temizliği."""
    return _purge(settings.EVENT_LOG_RETENTION_DAYS)
