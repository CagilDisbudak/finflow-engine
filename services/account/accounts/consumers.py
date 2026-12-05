"""Kafka command handlers for ``account.commands`` (consumer group ``account-service``).

``account.commands`` için Kafka komut işleyicileri (tüketici grubu ``account-service``).

Each handler runs one database transaction that
Her işleyici tek bir veritabanı işleminde şunları yapar:

1. claims the envelope in ``processed_events`` (inbox; a redelivered event is skipped),
   zarfı ``processed_events`` tablosuna yazar (aynı olay tekrar gelirse atlanır);
2. applies the command idempotently by natural key (``operation_id``) – re-sent commands carry a **new**
   ``event_id`` and get the original outcome re-emitted as a new reply event,
   komutu doğal anahtarla idempotent uygular; yeniden gönderilen komut orijinal sonucu yeni bir yanıtla alır;
3. writes the reply to the outbox (``key = payment_id``, ``causation_id = command event_id``,
   ``correlation_id`` propagated). / Yanıtı outbox'a yazar.

The Kafka offset is committed by the runtime only after this transaction committed (at-least-once).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.db import close_old_connections, transaction
from finflow_common.chaos import Chaos
from finflow_common.events import new_event
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import (
    CaptureFundsCommand,
    CreditFundsCommand,
    ReleaseFundsCommand,
    ReserveFundsCommand,
    SagaPayload,
    ValidatePaymentCommand,
)
from finflow_common.logging import get_logger
from finflow_common.messaging import NonRetryableError, RetryableError
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.outbox.django_app.services import add_to_outbox, claim_event
from pydantic import ValidationError

from accounts.services import funds, validation
from accounts.services.common import SERVICE, Reply

log = get_logger(__name__)

CONSUMER = SERVICE  # consumer group name == producer name (conventions §1)

Operation = Callable[[Any], Reply]


def reply_envelope(command: EventEnvelope, cmd: SagaPayload, reply: Reply) -> EventEnvelope:
    """Build the reply envelope for a command. / Komut için yanıt zarfını oluşturur."""
    return new_event(
        reply.event_type,
        reply.payload,
        producer=SERVICE,
        key=str(cmd.payment_id),
        correlation_id=command.correlation_id,
        causation_id=command.event_id,
    )


def handle_command(envelope: EventEnvelope, model: type[SagaPayload], operation: Operation) -> Reply | None:
    """Inbox claim + business operation + outbox reply in one transaction. Returns ``None`` for duplicates.

    Inbox kaydı + iş işlemi + outbox yanıtı tek işlemde. Tekrarlanan olay için ``None`` döner.
    """
    try:
        cmd = model.model_validate(envelope.payload)
    except ValidationError as exc:
        # Schema-invalid commands can never succeed: straight to the DLQ. / Geçersiz şema → doğrudan DLQ.
        raise NonRetryableError(f"invalid {envelope.event_type} payload: {exc}") from exc
    with transaction.atomic():
        if not claim_event(CONSUMER, envelope, service=SERVICE):
            return None
        reply = operation(cmd)
        add_to_outbox(reply_envelope(envelope, cmd, reply))
    log.info("command_handled", event_type=envelope.event_type, reply=reply.event_type,
             payment_id=str(cmd.payment_id), operation_id=getattr(cmd, "operation_id", None))
    return reply


def _operations(chaos: Chaos | None) -> dict[str, tuple[type[SagaPayload], Operation]]:
    return {
        "account.validate_payment": (ValidatePaymentCommand, validation.validate_payment),
        "account.reserve_funds": (ReserveFundsCommand, funds.reserve_funds),
        "account.release_funds": (ReleaseFundsCommand, funds.release_funds),
        "account.capture_funds": (CaptureFundsCommand, lambda cmd: funds.capture_funds(cmd, chaos=chaos)),
        "account.credit_funds": (CreditFundsCommand, funds.credit_funds),
    }


def build_handlers(chaos: Chaos | None = None, *, manage_connections: bool = False) -> dict[str, Handler]:
    """Handlers for ``MessageProcessor``. / ``MessageProcessor`` için işleyiciler.

    ``manage_connections=True`` (worker process) recycles stale/broken DB connections before each message,
    like Django does per HTTP request. Chaos faults ``unavailable`` / ``fail_processing`` raise a retryable
    error so the message goes through the retry topic.
    """

    def make(model: type[SagaPayload], operation: Operation) -> Handler:
        def handler(envelope: EventEnvelope, ctx: MessageContext) -> None:
            if manage_connections:
                close_old_connections()
            if chaos is not None and (chaos.active("unavailable") or chaos.active("fail_processing")):
                raise RetryableError("account-service is unavailable (simulated)")
            handle_command(envelope, model, operation)

        return handler

    return {event_type: make(model, op) for event_type, (model, op) in _operations(chaos).items()}
