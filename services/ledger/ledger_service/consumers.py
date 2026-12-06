"""Kafka handlers of the ledger service: ``account.created`` and ``ledger.commands``.

Defter servisinin Kafka işleyicileri: ``account.created`` ve ``ledger.commands``.

Every handler is an idempotent consumer (conventions §7): one DB transaction contains the inbox claim
(``processed_events``), the business change and the reply in the outbox. Re-sent saga commands carry a new
``event_id``, so posting is additionally idempotent by ``reference`` and re-emits the original outcome.
Her işleyici idempotent tüketicidir: inbox kaydı, iş değişikliği ve outbox'taki yanıt tek veritabanı
işlemindedir. Yeniden gönderilen saga komutları yeni ``event_id`` taşır; bu yüzden kayıt ayrıca
``reference`` ile idempotenttir ve orijinal sonucu yeniden yayımlar.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from finflow_common.chaos import Chaos
from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.events.schemas import (
    AccountCreated,
    EntryType,
    LedgerPosted,
    LedgerPostingFailed,
    PostedLine,
    PostLedgerEntryCommand,
    PostLedgerReversalCommand,
    SagaPayload,
)
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import Handler, MessageContext
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.metrics import LEDGER_POSTINGS
from finflow_common.money import MAX_AMOUNT
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session, sessionmaker

from ledger_service import CHAOS_NAME, SERVICE_NAME
from ledger_service.config import get_settings
from ledger_service.db import messaging
from ledger_service.domain.posting import EntrySpec, FailureCode, LineSpec, PostingRejected, UnknownAccount
from ledger_service.services import accounts as account_service
from ledger_service.services import sharded_posting
from ledger_service.services.posting import PostingResult
from ledger_service.shards import registry

log = get_logger(__name__)

CONSUMER = SERVICE_NAME
TOPICS = ["account.created", "ledger.commands"]


class _SagaReference(SagaPayload):
    """Minimal view of a malformed ledger command, enough to address a failure reply."""

    reference: str


class LedgerConsumers:
    """Handlers bound to a session factory and a chaos switch. / Oturum fabrikasına bağlı işleyiciler."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        chaos: Chaos | None = None,
        unknown_account_max_attempts: int | None = None,
    ) -> None:
        settings = get_settings()
        self.session_factory = session_factory
        self.chaos = chaos if chaos is not None else Chaos(CHAOS_NAME, settings.redis_url)
        self.unknown_account_max_attempts = (
            unknown_account_max_attempts if unknown_account_max_attempts is not None
            else settings.unknown_account_max_attempts
        )

    def handlers(self) -> dict[str, Handler]:
        return {
            "account.created": self.handle_account_created,
            "ledger.post_entry": self.handle_post_entry,
            "ledger.post_reversal": self.handle_post_reversal,
        }

    # ---------------------------------------------------------------------------------- helpers
    def _check_available(self) -> None:
        # Simulated ledger outage: the broker re-delivers later (saga timeouts never fail the ledger step).
        # Simüle defter kesintisi: mesaj daha sonra yeniden teslim edilir.
        if self.chaos.active("unavailable"):
            raise RetryableError("ledger-service unavailable (simulated)")

    @staticmethod
    def _reply(event_type: str, payload: BaseModel | dict[str, Any], env: EventEnvelope, key: str) -> EventEnvelope:
        return new_event(event_type, payload, producer=SERVICE_NAME, key=key, correlation_id=env.correlation_id,
                         causation_id=env.event_id)

    def _posted_reply(self, env: EventEnvelope, cmd: SagaPayload, result: PostingResult) -> EventEnvelope:
        payload = LedgerPosted(
            saga_id=cmd.saga_id,
            payment_id=cmd.payment_id,
            step=cmd.step,
            entry_id=result.entry_id,
            reference=result.reference,
            entry_type=result.entry_type,
            currency=result.currency,
            reverses_reference=result.reverses_reference,
            posted_at=result.posted_at,
            lines=[
                PostedLine(
                    account_ref=line.account_ref,
                    ledger_account_id=line.ledger_account_id,
                    customer_id=line.customer_id,
                    direction=line.direction,
                    amount=line.amount,
                    # finflow-common caps MoneyAmount at MAX_AMOUNT; an aggregate balance may exceed it.
                    # MoneyAmount üst sınırı aşan bakiye için alan boş bırakılır (alan isteğe bağlıdır).
                    balance_after=line.balance_after if abs(line.balance_after) <= MAX_AMOUNT else None,
                    currency=line.currency,
                )
                for line in result.lines
            ],
        )
        return self._reply("ledger.posted", payload, env, str(cmd.payment_id))

    def _failed_reply(self, env: EventEnvelope, cmd: SagaPayload, reference: str, code: str,
                      reason: str) -> EventEnvelope:
        payload = LedgerPostingFailed(saga_id=cmd.saga_id, payment_id=cmd.payment_id, step=cmd.step,
                                      reason_code=code, reason=reason[:1000], reference=reference)
        return self._reply("ledger.posting_failed", payload, env, str(cmd.payment_id))

    def _reject_malformed(self, env: EventEnvelope, exc: ValidationError) -> None:
        """Answer a schema-invalid command with ``INVALID_ENTRY`` so the saga does not hang.

        Şemaya uymayan komuta ``INVALID_ENTRY`` ile yanıt verilir; saga askıda kalmaz.
        """
        try:
            ref = _SagaReference.model_validate(env.payload)
        except ValidationError as inner:
            raise NonRetryableError(f"invalid {env.event_type} payload: {inner.error_count()} error(s)") from exc
        reason = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])
        with self.session_factory.begin() as session:
            if not messaging.claim(session, CONSUMER, env):
                return
            messaging.add(session, self._failed_reply(env, ref, ref.reference, FailureCode.INVALID_ENTRY,
                                                      f"Invalid command: {reason}"))
        LEDGER_POSTINGS.labels("UNKNOWN", "rejected").inc()

    def _run_posting(
        self,
        env: EventEnvelope,
        ctx: MessageContext,
        cmd: SagaPayload,
        reference: str,
        entry_type: str,
        operation: Callable[[Session], PostingResult],
    ) -> None:
        outcome = "rejected"
        try:
            with self.session_factory.begin() as session:
                if not messaging.claim(session, CONSUMER, env):
                    return  # duplicate delivery → already applied / tekrar teslimat → zaten uygulandı
                try:
                    result = operation(session)
                    reply = self._posted_reply(env, cmd, result)
                    outcome = "replayed" if result.replayed else "posted"
                except UnknownAccount as exc:
                    # account.created may still be on its way (no ordering across topics) → retry a few times.
                    # account.created henüz gelmemiş olabilir (topic'ler arası sıra yok) → birkaç kez yeniden dene.
                    if ctx.attempt < self.unknown_account_max_attempts:
                        raise RetryableError(exc.reason) from exc
                    reply = self._failed_reply(env, cmd, reference, exc.code, exc.reason)
                except PostingRejected as exc:
                    reply = self._failed_reply(env, cmd, reference, exc.code, exc.reason)
                messaging.add(session, reply)
        except (IntegrityError, OperationalError) as exc:
            # Concurrent duplicate (UNIQUE reference / reverses_entry_id), serialization or connection
            # problem: the whole transaction rolled back → retry; the re-check then replays.
            # Eşzamanlı kopya veya bağlantı sorunu: işlem geri alındı → yeniden dene.
            raise RetryableError(f"transient database error: {exc.__class__.__name__}") from exc
        LEDGER_POSTINGS.labels(entry_type, outcome).inc()
        log.info("ledger_command_handled", event_type=env.event_type, reference=reference, outcome=outcome,
                 reply=reply.event_type)

    # --------------------------------------------------------------------------------- handlers
    def handle_account_created(self, env: EventEnvelope, ctx: MessageContext) -> None:
        """Open the customer's ledger account (idempotent). / Müşterinin defter hesabını açar (idempotent)."""
        self._check_available()
        event = AccountCreated.model_validate(env.payload)
        reg = registry()
        shard = reg.tenant_shard(event.tenant)
        if shard != 0:
            # The account lives in its tenant's shard; the directory and the inbox record in shard 0 follow.
            # Hesap kiracısının parçasında açılır; dizin ve inbox kaydı ardından parça 0'da yazılır.
            with reg.factory(shard).begin() as shard_session:
                account_service.open_from_event(shard_session, event)
        with self.session_factory.begin() as session:
            if not messaging.claim(session, CONSUMER, env):
                return
            if reg.sharded:
                reg.remember(session, str(event.account_id), shard, event.tenant)
            if shard == 0:
                account_service.open_from_event(session, event)

    def handle_post_entry(self, env: EventEnvelope, ctx: MessageContext) -> None:
        """``ledger.post_entry`` → ``ledger.posted`` | ``ledger.posting_failed``."""
        self._check_available()
        try:
            cmd = PostLedgerEntryCommand.model_validate(env.payload)
        except ValidationError as exc:
            self._reject_malformed(env, exc)
            return
        spec = EntrySpec(
            reference=cmd.reference,
            entry_type=cmd.entry_type,
            currency=cmd.currency,
            lines=tuple(LineSpec(account_ref=line.account_ref, direction=line.direction, amount=line.amount,
                                 currency=line.currency if line.currency != cmd.currency else None)
                        for line in cmd.lines),
            payment_id=cmd.payment_id,
            description=cmd.description,
            correlation_id=env.correlation_id,
        )
        self._run_posting(env, ctx, cmd, cmd.reference, str(cmd.entry_type),
                          lambda session: sharded_posting.post_entry_routed(session, spec))

    def handle_post_reversal(self, env: EventEnvelope, ctx: MessageContext) -> None:
        """``ledger.post_reversal`` → ``ledger.posted`` (REVERSAL) | ``ledger.posting_failed``."""
        self._check_available()
        try:
            cmd = PostLedgerReversalCommand.model_validate(env.payload)
        except ValidationError as exc:
            self._reject_malformed(env, exc)
            return
        self._run_posting(
            env, ctx, cmd, cmd.reference, EntryType.REVERSAL.value,
            lambda session: sharded_posting.post_reversal_routed(
                session,
                reference=cmd.reference,
                original_reference=cmd.original_reference,
                payment_id=cmd.payment_id,
                reason=cmd.reason,
                correlation_id=env.correlation_id,
            ),
        )


def build_handlers(
    session_factory: sessionmaker[Session] | None = None, chaos: Chaos | None = None
) -> dict[str, Handler]:
    """Handlers wired to the service database. / Servis veritabanına bağlı işleyiciler."""
    from ledger_service.db import SessionLocal

    return LedgerConsumers(session_factory or SessionLocal, chaos=chaos).handlers()
