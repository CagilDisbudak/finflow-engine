"""Celery tasks for reports. / Rapor Celery görevleri."""

from __future__ import annotations

from celery import shared_task
from django.conf import settings

from projections.services import refresh_daily_summaries as _refresh


@shared_task(name="reports.tasks.refresh_daily_summaries")
def refresh_daily_summaries() -> int:
    """Refresh the daily summary rollup (every 5 min). / Günlük özet tablosunu yeniler (5 dakikada bir)."""
    return _refresh(settings.DAILY_SUMMARY_REFRESH_DAYS)
