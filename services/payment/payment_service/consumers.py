"""Kafka handlers of the ``payment-service`` consumer group: ``(envelope, ctx) -> None``.

``payment-service`` tüketici grubunun Kafka işleyicileri.

* ``payment.transition_status`` (topic ``payment.commands``) → state machine. Same status → no-op;
  out-of-order / invalid → :class:`RetryableError` (retried with backoff, DLQ after max retries).
  Aynı durum → etkisiz; sırasız/geçersiz → yeniden denenebilir hata.
* ``account.created`` / ``account.status_changed`` → ``account_directory`` projection.

Each handler runs in ONE transaction that starts with the inbox claim (``processed_events``); raising
rolls everything back, including the claim, so a retried message is processed again.
Her işleyici inbox kaydıyla başlayan TEK bir işlemde çalışır; hata durumunda kayıt da geri alınır.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.chaos import Chaos
from finflow_common.events import EventEnvelope
from finflow_common.events.schemas import AccountCreated, AccountStatusChanged, TransitionPaymentStatusCommand
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.outbox.sqlalchemy import Messaging
from payment_service.db import CONSUMER
from payment_service.domain.rules import normalize_account_number
from payment_service.domain.state_machine import InvalidTransition
from payment_service.repositories import AccountDirectoryRepository, PaymentRepository
from payment_service.services.lifecycle import PaymentLifecycle

log = get_logger(__name__)

#: Topics consumed by the worker. / Worker'ın tükettiği topic'ler.
TOPICS = ["payment.commands", "account.created", "account.status_changed"]


class PaymentConsumers:
    def __init__(self, session_factory: sessionmaker[Session], messaging: Messaging, lifecycle: PaymentLifecycle,
                 *, chaos: Chaos | None = None, consumer: str = CONSUMER) -> None:
        self.session_factory = session_factory
        self.messaging = messaging
        self.lifecycle = lifecycle
        self.chaos = chaos
        self.consumer = consumer

    def handlers(self) -> dict[str, Handler]:
        return {
            "payment.transition_status": self._guard(self.handle_transition_status),
            "account.created": self._guard(self.handle_account_created),
            "account.status_changed": self._guard(self.handle_account_status_changed),
        }

    def _guard(self, handler: Handler) -> Handler:
        """Chaos ``unavailable`` / ``fail_processing`` → retryable failure. / Chaos → yeniden denenebilir hata."""

        def _wrapped(env: EventEnvelope, ctx: MessageContext) -> None:
            if self.chaos is not None and (self.chaos.active("unavailable") or self.chaos.active("fail_processing")):
                raise RetryableError("payment-service unavailable (simulated)")
            handler(env, ctx)

        return _wrapped

    # ------------------------------------------------------------------ payment.transition_status
    def handle_transition_status(self, env: EventEnvelope, ctx: MessageContext) -> None:
        """Apply an orchestrator status command via the state machine. / Orkestratör durum komutunu uygular."""
        cmd = TransitionPaymentStatusCommand.model_validate(env.payload)
        with self.session_factory() as session, session.begin():
            if not self.messaging.claim(session, self.consumer, env):
                return  # duplicate delivery → already applied / zaten uygulandı
            payment = PaymentRepository(session).get(cmd.payment_id, lock=True)
            if payment is None:
                # Payments are committed before payment.requested is published: an unknown id is corrupt data.
                raise NonRetryableError(f"unknown payment {cmd.payment_id}")
            try:
                plan = self.lifecycle.transition(
                    session, payment, cmd.to_status, actor=f"orchestrator:{cmd.saga_id}",
                    reason_code=cmd.reason_code, reason=cmd.reason,
                    saga_step=cmd.step.value if cmd.step else None, ledger_reference=cmd.ledger_reference,
                )
            except InvalidTransition as exc:
                # Rolls back the inbox claim too → the retry re-evaluates once earlier commands arrived.
                # Inbox kaydı da geri alınır → önceki komutlar geldikten sonra tekrar değerlendirilir.
                raise RetryableError(str(exc)) from exc
            if plan.noop:
                log.info("transition_noop", payment_id=str(payment.id), status=payment.status)

    # ------------------------------------------------------------------ account projection
    def handle_account_created(self, env: EventEnvelope, ctx: MessageContext) -> None:
        evt = AccountCreated.model_validate(env.payload)
        with self.session_factory() as session, session.begin():
            if not self.messaging.claim(session, self.consumer, env):
                return
            AccountDirectoryRepository(session).upsert_created(
                account_id=evt.account_id, customer_id=evt.customer_id,
                account_number=normalize_account_number(evt.account_number), currency=evt.currency,
                account_type=evt.account_type.value, status=evt.status.value, created_at=evt.created_at,
            )

    def handle_account_status_changed(self, env: EventEnvelope, ctx: MessageContext) -> None:
        evt = AccountStatusChanged.model_validate(env.payload)
        with self.session_factory() as session, session.begin():
            if not self.messaging.claim(session, self.consumer, env):
                return
            applied = AccountDirectoryRepository(session).apply_status_change(evt.account_id, evt.to_status.value,
                                                                              evt.changed_at)
            if applied is None:
                # No cross-topic ordering: account.created may still be on its way.
                # Topic'ler arası sıralama yok: account.created henüz gelmemiş olabilir.
                raise RetryableError(f"account {evt.account_id} not projected yet")
            if applied is False:
                log.info("stale_account_status_ignored", account_id=str(evt.account_id))


def build_handlers(session_factory: sessionmaker[Session], messaging: Messaging,
                   chaos: Chaos | None = None) -> dict[str, Callable[[EventEnvelope, MessageContext], None]]:
    return PaymentConsumers(session_factory, messaging, PaymentLifecycle(messaging), chaos=chaos).handlers()
