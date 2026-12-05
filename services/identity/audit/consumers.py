"""Kafka handlers of the identity worker (``audit.recorded`` → ``audit_logs``).

Identity worker Kafka işleyicileri (``audit.recorded`` → ``audit_logs``).

Idempotent consumer: inbox claim (``processed_events``) and the insert run in ONE transaction; the
``audit_id`` primary key is a second, natural de-duplication key.
İdempotent tüketici: inbox kaydı ve ekleme tek işlemde yapılır; ``audit_id`` ikinci tekillik anahtarıdır.
"""

from __future__ import annotations

from functools import lru_cache

from django.conf import settings
from django.db import transaction
from finflow_common.chaos import Chaos
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import AuditRecorded
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.outbox.django_app.services import claim_event
from pydantic import ValidationError

from audit.services import record_audit

log = get_logger(__name__)

AUDIT_CONSUMER = "identity-service.audit-recorded"
AUDIT_TOPICS = ["audit.recorded"]


@lru_cache(maxsize=1)
def get_chaos() -> Chaos:
    return Chaos(settings.CHAOS_SERVICE_NAME, settings.REDIS_URL or None)


def handle_audit_recorded(envelope: EventEnvelope, ctx: MessageContext) -> None:
    chaos = get_chaos()
    if chaos.active("unavailable") or chaos.active("fail_processing"):
        raise RetryableError("chaos: identity consumer unavailable")
    try:
        payload = AuditRecorded.model_validate(envelope.payload)
    except ValidationError as exc:
        # Schema-invalid payloads can never succeed → DLQ directly. / Şemaya aykırı içerik doğrudan DLQ'ya.
        raise NonRetryableError(f"invalid audit.recorded payload: {exc.error_count()} error(s)") from exc

    with transaction.atomic():
        if not claim_event(AUDIT_CONSUMER, envelope, service=settings.SERVICE_NAME):
            return  # duplicate delivery – already stored / kopya teslimat – zaten kaydedildi
        record_audit(envelope, payload)
    log.debug("audit_recorded_stored", audit_id=str(payload.audit_id), action=payload.action)


def handlers() -> dict[str, Handler]:
    return {"audit.recorded": handle_audit_recorded}
