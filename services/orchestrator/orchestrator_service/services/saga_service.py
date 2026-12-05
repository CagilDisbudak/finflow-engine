"""Saga application service: load → decide (pure) → persist + outbox, in the caller's transaction.

Saga uygulama servisi: yükle → karar ver (saf) → kalıcılaştır + outbox; hepsi çağıranın işleminde.

ARCHITECTURE §6.2: saga state and the next command are written in **one** orchestrator transaction. The
consumer handler opens that transaction, claims the event in the inbox and calls :meth:`SagaService.process`;
the saga row is locked with ``SELECT … FOR UPDATE`` so replies of one saga are applied strictly one by one.
Saga durumu ve sonraki komut **tek** bir işlemde yazılır. Tüketici işleyicisi işlemi açar, olayı inbox'a
kaydeder ve :meth:`SagaService.process` metodunu çağırır; saga satırı ``SELECT … FOR UPDATE`` ile kilitlenir.
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from finflow_common.audit import audit_event
from finflow_common.auth.principal import Principal
from finflow_common.events.catalog import validate_envelope_payload
from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.events.schemas import PaymentRequested, PaymentReversalRequested, SagaType
from finflow_common.logging import get_logger
from sqlalchemy.orm import Session

from orchestrator_service.config import OrchestratorSettings
from orchestrator_service.db import CONSUMER_GROUP, messaging
from orchestrator_service.domain import engine
from orchestrator_service.domain.model import (
    TERMINAL_STATUSES,
    TIMED_STATUSES,
    Decision,
    IncomingEvent,
    InvalidSagaOperation,
    saga_type_for,
)
from orchestrator_service.domain.policy import retry_delay
from orchestrator_service.models import Saga
from orchestrator_service.repositories import SagaRepository, state_columns, to_state

log = get_logger(__name__)

Clock = Callable[[], datetime]


def utcnow() -> datetime:
    return datetime.now(UTC)


class SagaNotFound(Exception):  # noqa: N818 - domain vocabulary
    pass


class SagaService:
    def __init__(self, settings: OrchestratorSettings, *, clock: Clock = utcnow,
                 rng: random.Random | None = None) -> None:
        self.settings = settings
        self.clock = clock
        self.rng = rng or random.Random()  # noqa: S311 - jitter, not security

    # --------------------------------------------------------------------------- scheduling
    def next_retry_at(self, attempts: int, now: datetime) -> datetime:
        delay = retry_delay(attempts, base=self.settings.saga_step_timeout_seconds,
                            cap=self.settings.saga_retry_cap_seconds,
                            jitter_ratio=self.settings.saga_retry_jitter_ratio, jitter_draw=self.rng.random())
        return now + timedelta(seconds=delay)

    # ------------------------------------------------------------------------------ dispatch
    def process(self, session: Session, env: EventEnvelope) -> Decision | None:
        """Apply one consumed message (inbox already claimed by the caller). / Tüketilen tek mesajı uygula."""
        # Contract check first: a malformed message is a DLQ case even if no saga matches it.
        # Önce sözleşme kontrolü: bozuk mesaj, eşleşen saga olmasa bile DLQ'ya gider.
        validate_envelope_payload(env.event_type, env.payload)
        if env.event_type == "payment.requested":
            return self._start_payment(session, env)
        if env.event_type == "payment.reversal_requested":
            return self._start_reversal(session, env)
        repo = SagaRepository(session)
        row = self._locate(repo, env)
        if row is None:
            # Replies are only produced for commands we sent in the same transaction as the saga row,
            # so a missing saga means a foreign/obsolete message: acknowledge and move on.
            # Yanıtlar yalnızca saga satırıyla aynı işlemde gönderilen komutlara gelir; saga yoksa mesaj yabancıdır.
            log.warning("saga_not_found", event_type=env.event_type, event_id=str(env.event_id))
            return None
        decision = engine.advance(to_state(row), _incoming(env), now=self.clock())
        self.apply(session, row, decision, causation_id=env.event_id)
        return decision

    def _locate(self, repo: SagaRepository, env: EventEnvelope) -> Saga | None:
        payload = env.payload
        payment_id = _uuid(payload.get("payment_id"))
        if env.event_type == "payment.cancellation_requested":
            return repo.find_forward(payment_id, lock=True) if payment_id else None
        saga_id = _uuid(payload.get("saga_id"))
        if saga_id is not None:
            row = repo.get(saga_id, lock=True)
            if row is not None:
                return row
        if payment_id is None:
            return None
        if env.event_type == "fraud.reviewed":
            return repo.find_forward(payment_id, lock=True)
        candidates = repo.for_payment(payment_id, lock=True)
        if env.event_type.startswith("ledger."):
            # Ledger replies may omit saga_id: REV-… belongs to the reversal saga if one is running.
            ref = str(payload.get("reference", ""))
            if ref.startswith("REV-"):
                running_reversal = [r for r in candidates if r.saga_type == SagaType.REVERSAL.value
                                    and r.status not in {s.value for s in TERMINAL_STATUSES}]
                if running_reversal:
                    return running_reversal[0]
        active = [r for r in candidates if r.status not in {s.value for s in TERMINAL_STATUSES}]
        return (active or candidates or [None])[0]

    # -------------------------------------------------------------------------------- starts
    def _start_payment(self, session: Session, env: EventEnvelope) -> Decision:
        request = PaymentRequested.model_validate(env.payload)
        saga_type = saga_type_for(request.payment_type)
        now = self.clock()
        repo = SagaRepository(session)
        existing = repo.get_by_payment(request.payment_id, saga_type, lock=True)
        if existing is None:
            decision = engine.start_payment_saga(request, saga_id=uuid.uuid4(), now=now, event_id=env.event_id)
            if self._insert(session, decision, env, customer_id=request.initiator_id, now=now):
                return decision
            existing = repo.get_by_payment(request.payment_id, saga_type, lock=True)
        assert existing is not None  # noqa: S101 - INV-9 guarantees the row after a conflict
        decision = engine.on_duplicate_request(to_state(existing), _incoming(env), now=now)
        self.apply(session, existing, decision, causation_id=env.event_id)
        return decision

    def _start_reversal(self, session: Session, env: EventEnvelope) -> Decision:
        request = PaymentReversalRequested.model_validate(env.payload)
        now = self.clock()
        repo = SagaRepository(session)
        existing = repo.get_by_payment(request.payment_id, SagaType.REVERSAL, lock=True)
        if existing is None:
            # The forward saga (same database) knows who owns the accounts → better notifications.
            # İleri saga (aynı veritabanı) hesap sahiplerini bilir → daha iyi bildirimler.
            forward = repo.find_forward(request.payment_id)
            fctx = forward.context if forward is not None else {}
            decision = engine.start_reversal_saga(
                request, saga_id=uuid.uuid4(), now=now, event_id=env.event_id,
                source_customer_id=_uuid(fctx.get("source_customer_id")),
                destination_customer_id=_uuid(fctx.get("destination_customer_id")),
            )
            if self._insert(session, decision, env, customer_id=request.initiator_id, now=now):
                return decision
            existing = repo.get_by_payment(request.payment_id, SagaType.REVERSAL, lock=True)
        assert existing is not None  # noqa: S101
        decision = engine.on_duplicate_request(to_state(existing), _incoming(env), now=now)
        self.apply(session, existing, decision, causation_id=env.event_id)
        return decision

    def _insert(self, session: Session, decision: Decision, env: EventEnvelope, *, customer_id: uuid.UUID,
                now: datetime) -> bool:
        state = decision.new_state
        envelopes, tracked_id = self._envelopes(decision, env.correlation_id, env.event_id)
        values: dict[str, Any] = {
            "id": state.saga_id, "payment_id": state.payment_id, "saga_type": str(state.saga_type),
            "payment_type": str(state.context.payment_type), "customer_id": customer_id,
            "correlation_id": env.correlation_id[:64], "last_command_id": tracked_id, "version": 1,
            "created_at": now, "updated_at": now,
            "next_retry_at": self._timer(decision, None, now),
            "completed_at": now if state.status in TERMINAL_STATUSES else None,
            **state_columns(state),
        }
        if not SagaRepository(session).insert_if_absent(values):
            return False
        for envelope in envelopes:
            messaging.add(session, envelope)
        SagaRepository(session).write_steps(state.saga_id, decision.step_log, tracked_id, now)
        log.info("saga_started", saga_id=str(state.saga_id), payment_id=str(state.payment_id),
                 saga_type=str(state.saga_type), status=str(state.status), step=str(state.current_step))
        return True

    # --------------------------------------------------------------------------------- apply
    def apply(self, session: Session, row: Saga, decision: Decision, *, causation_id: uuid.UUID | None) -> None:
        """Persist a decision on a locked saga row and stage its messages in the outbox.

        Kararı kilitli saga satırına yazar ve mesajlarını outbox'a ekler (aynı işlem).
        """
        now = self.clock()
        envelopes, tracked_id = self._envelopes(decision, row.correlation_id, causation_id)
        for envelope in envelopes:
            messaging.add(session, envelope)
        if decision.accepted:
            state = decision.new_state
            for column, value in state_columns(state).items():
                setattr(row, column, value)
            row.next_retry_at = self._timer(decision, row.next_retry_at, now)
            if tracked_id is not None:
                row.last_command_id = tracked_id
            if state.status in TERMINAL_STATUSES and row.completed_at is None:
                row.completed_at = now
            row.updated_at = now
        SagaRepository(session).write_steps(row.id, decision.step_log, tracked_id, now)
        session.flush()
        if decision.accepted:
            log.info("saga_advanced", saga_id=str(row.id), status=row.status, step=row.current_step,
                     attempts=row.attempts)

    def _timer(self, decision: Decision, current: datetime | None, now: datetime) -> datetime | None:
        """Timeout bookkeeping: new command → (re)arm; no awaited reply → disarm; otherwise keep.

        Zaman aşımı: yeni komut → kur; beklenen yanıt yok → kaldır; aksi hâlde koru.
        """
        state = decision.new_state
        if decision.tracked_command is not None:
            return self.next_retry_at(state.attempts, now)
        if state.status not in TIMED_STATUSES:
            return None
        return current

    def _envelopes(self, decision: Decision, correlation_id: str, causation_id: uuid.UUID | str | None
                   ) -> tuple[list[EventEnvelope], uuid.UUID | None]:
        envelopes: list[EventEnvelope] = []
        tracked_id: uuid.UUID | None = None
        for emit in decision.commands_to_emit:
            # A fresh event_id every time – also for re-sends (outbox rows are unique by event_id).
            # Her seferinde yeni event_id – yeniden gönderimlerde de (outbox satırları event_id ile benzersiz).
            envelope = new_event(emit.event_type, dict(emit.payload), producer=CONSUMER_GROUP, key=emit.key,
                                 correlation_id=correlation_id,
                                 causation_id=str(causation_id) if causation_id else None)
            envelopes.append(envelope)
            if emit.tracked:
                tracked_id = envelope.event_id
        return envelopes, tracked_id

    # ------------------------------------------------------------------------- operator retry
    def retry(self, session: Session, saga_id: uuid.UUID, principal: Principal | None = None) -> Saga:
        """Resume a STUCK saga (ADMIN): fresh attempt budget, current command re-sent with a new event id.

        STUCK sagayı sürdür (ADMIN): deneme sayacı sıfırlanır, mevcut komut yeni event_id ile gönderilir.
        """
        repo = SagaRepository(session)
        row = repo.get(saga_id, lock=True)
        if row is None:
            raise SagaNotFound(str(saga_id))
        decision = engine.retry_stuck(to_state(row), now=self.clock())  # raises InvalidSagaOperation
        self.apply(session, row, decision, causation_id=row.last_command_id)
        messaging.add(session, audit_event(
            service=CONSUMER_GROUP, action="saga.retry", resource_type="saga", resource_id=row.id,
            principal=principal, details={"payment_id": str(row.payment_id), "step": row.current_step,
                                          "resumed_status": row.status},
        ))
        return row


def _incoming(env: EventEnvelope) -> IncomingEvent:
    return IncomingEvent(event_type=env.event_type, payload=env.payload, event_id=env.event_id,
                         occurred_at=env.occurred_at, causation_id=env.causation_id)


def _uuid(value: Any) -> uuid.UUID | None:
    if value is None or value == "":
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


__all__ = ["InvalidSagaOperation", "SagaNotFound", "SagaService", "utcnow"]
