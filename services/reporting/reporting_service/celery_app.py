"""Celery application (worker + beat): reconciliation, daily summary rollup, event-log retention.

Celery uygulaması (işçi + zamanlayıcı): mutabakat, günlük özet tablosu ve olay günlüğü saklama süresi.
Run / Çalıştır: ``celery -A reporting_service.celery_app worker -B -l info --concurrency 2``
"""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "reporting_service.settings")

app = Celery("reporting_service")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks(["events", "reports", "reconciliation"])
