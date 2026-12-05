"""Celery application with beat schedule (``celery -A payment_service.celery_app worker -B``).

Beat zamanlamalı Celery uygulaması.

* ``dispatch_scheduled_payments`` every 15 s – sends due scheduled transfers (FR-PAY-3).
  Vadesi gelen zamanlanmış transferleri 15 saniyede bir gönderir.
* ``purge_expired_idempotency_keys`` hourly – idempotency retention (FR-IDEM-6, default 24 h).
  Süresi dolan idempotency anahtarlarını saatte bir siler.

Both tasks are idempotent and safe to run concurrently (row locks / ``SKIP LOCKED``).
Her iki görev de idempotent ve eşzamanlı çalışmaya karşı güvenlidir.
"""

from __future__ import annotations

from celery import Celery

from payment_service.config import get_settings

_settings = get_settings()

celery_app = Celery("payment_service", broker=_settings.broker_url, include=["payment_service.tasks"])
celery_app.conf.update(
    timezone="UTC",
    enable_utc=True,
    task_ignore_result=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "dispatch-scheduled-payments": {
            "task": "payment_service.tasks.dispatch_scheduled_payments",
            "schedule": _settings.scheduled_dispatch_interval_seconds,
            "options": {"expires": _settings.scheduled_dispatch_interval_seconds},
        },
        "purge-expired-idempotency-keys": {
            "task": "payment_service.tasks.purge_expired_idempotency_keys",
            "schedule": _settings.idempotency_purge_interval_seconds,
        },
    },
)

#: Conventional alias used by ``celery -A payment_service.celery_app``.
app = celery_app
