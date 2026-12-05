"""Celery tasks (thin wrappers around application services). / Celery görevleri (ince sarmalayıcılar)."""

from __future__ import annotations

from finflow_common.context import set_correlation_id
from payment_service.celery_app import celery_app
from payment_service.config import get_settings
from payment_service.db import SessionLocal, messaging
from payment_service.services.idempotency import IdempotencyService
from payment_service.services.scheduler import ScheduledPaymentDispatcher


@celery_app.task(name="payment_service.tasks.dispatch_scheduled_payments")
def dispatch_scheduled_payments() -> int:
    """Dispatch due scheduled transfers. / Vadesi gelen zamanlanmış transferleri gönderir."""
    set_correlation_id(None)
    settings = get_settings()
    return ScheduledPaymentDispatcher(SessionLocal, messaging,
                                      batch_size=settings.scheduled_dispatch_batch_size).dispatch_due()


@celery_app.task(name="payment_service.tasks.purge_expired_idempotency_keys")
def purge_expired_idempotency_keys() -> int:
    """Delete idempotency keys past ``expires_at``. / Süresi dolan idempotency anahtarlarını siler."""
    set_correlation_id(None)
    settings = get_settings()
    service = IdempotencyService(SessionLocal, ttl_hours=settings.idempotency_ttl_hours)
    return service.purge_expired(settings.idempotency_purge_batch_size)
