"""Kafka handlers of the orchestrator (consumer group ``orchestrator-service``, ARCHITECTURE §7.2).

Orkestratörün Kafka işleyicileri (tüketici grubu ``orchestrator-service``).

Handler pattern (service conventions §7) / İşleyici kalıbı:
``BEGIN → processed_events claim (inbox) → SELECT saga FOR UPDATE → pure decision → UPDATE saga + saga_steps
+ outbox rows → COMMIT``. A duplicate delivery of the same event id is acknowledged without effect; a re-sent
reply with a new event id is rejected by the saga's step matching (recorded as ``IGNORED``).
Aynı event_id ile tekrar teslim etkisiz onaylanır; yeni event_id ile tekrar gelen yanıt adım eşleştirmesiyle
reddedilir (``IGNORED`` olarak kaydedilir).
"""

from __future__ import annotations

import os

from finflow_common.chaos import Chaos
from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from orchestrator_service.db import CONSUMER_GROUP, messaging
from orchestrator_service.services.saga_service import SagaService

log = get_logger(__name__)

CONSUMER = CONSUMER_GROUP

#: Every event type routed to the orchestrator group (ARCHITECTURE §7.2). / Orkestratör grubuna gelen olaylar.
CONSUMED_EVENT_TYPES: tuple[str, ...] = (
    "payment.requested",
    "payment.reversal_requested",
    "payment.cancellation_requested",
    "account.validated",
    "account.validation_failed",
    "funds.reserved",
    "funds.reservation_failed",
    "funds.released",
    "funds.captured",
    "funds.capture_failed",
    "funds.credited",
    "funds.credit_failed",
    "ledger.posted",
    "ledger.posting_failed",
    "fraud.checked",
    "fraud.reviewed",
)
CONSUMED_TOPICS: list[str] = sorted({topic_for(t) for t in CONSUMED_EVENT_TYPES})


def make_handler(service: SagaService, session_factory: sessionmaker[Session], chaos: Chaos | None = None) -> Handler:
    def handle(env: EventEnvelope, ctx: MessageContext) -> None:
        if chaos is not None and (chaos.active("unavailable") or chaos.active("fail_processing")):
            raise RetryableError("orchestrator unavailable (simulated)")
        try:
            with session_factory.begin() as session:  # one transaction / tek işlem
                if not messaging.claim(session, CONSUMER, env):
                    return  # duplicate → already applied / tekrar → zaten uygulandı
                service.process(session, env)
        except ValidationError as exc:
            # Schema-invalid payloads never become valid by retrying. / Şemaya aykırı içerik tekrarla düzelmez.
            raise NonRetryableError(f"invalid {env.event_type} payload: {exc.error_count()} error(s)") from exc
        if chaos is not None and chaos.active("crash_after_commit"):
            # Simulated crash between DB commit and offset commit → redelivery → inbox dedupe.
            # DB commit ile offset commit arasında simüle çökme → tekrar teslim → inbox tekilleştirir.
            log.error("chaos_crash_after_commit", event_type=env.event_type)
            os._exit(17)

    return handle


def build_handlers(service: SagaService, session_factory: sessionmaker[Session],
                   chaos: Chaos | None = None) -> dict[str, Handler]:
    handler = make_handler(service, session_factory, chaos)
    return dict.fromkeys(CONSUMED_EVENT_TYPES, handler)
