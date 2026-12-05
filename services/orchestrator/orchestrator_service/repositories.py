"""Data access for sagas and saga steps (repository pattern). / Saga ve saga adımları için veri erişimi.

Row locks / Satır kilitleri:
* message handlers lock the saga row with ``SELECT … FOR UPDATE`` (serialises replies of one saga);
  mesaj işleyicileri saga satırını ``SELECT … FOR UPDATE`` ile kilitler.
* the recovery loop uses ``FOR UPDATE SKIP LOCKED`` so several workers never re-send the same command twice.
  kurtarma döngüsü ``FOR UPDATE SKIP LOCKED`` kullanır; birden çok worker aynı komutu iki kez göndermez.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from finflow_common.events.schemas import SagaStatus, SagaStep, SagaType
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from orchestrator_service.domain.model import (
    ACTIVE_STATUSES,
    CLOSING_STEP_STATUSES,
    TERMINAL_STATUSES,
    TIMED_STATUSES,
    PendingCommand,
    SagaContext,
    SagaState,
    StepLogEntry,
    StepStatus,
)
from orchestrator_service.models import Saga, SagaStepRecord


# ------------------------------------------------------------------------------------- mapping
def to_state(row: Saga) -> SagaState:
    last = None
    if row.last_command_type and row.last_command_payload is not None:
        last = PendingCommand(row.last_command_type, row.last_command_payload, str(row.payment_id))
    return SagaState(
        saga_id=row.id, payment_id=row.payment_id, saga_type=SagaType(row.saga_type), status=SagaStatus(row.status),
        current_step=SagaStep(row.current_step), context=SagaContext.from_json(row.context), attempts=row.attempts,
        failure_code=row.failure_code, failure_reason=row.failure_reason, last_command=last,
    )


def state_columns(state: SagaState) -> dict[str, Any]:
    cmd = state.last_command
    return {
        "status": str(state.status),
        "current_step": str(state.current_step),
        "context": state.context.to_json(),
        "attempts": state.attempts,
        "failure_code": state.failure_code,
        "failure_reason": state.failure_reason,
        "last_command_type": cmd.event_type if cmd else None,
        "last_command_payload": dict(cmd.payload) if cmd else None,
    }


@dataclass(frozen=True)
class SagaFilters:
    status: SagaStatus | None = None
    saga_type: SagaType | None = None
    payment_id: uuid.UUID | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    ordering: str = "-created_at"


_ORDERING = {
    "created_at": Saga.created_at.asc(),
    "-created_at": Saga.created_at.desc(),
    "updated_at": Saga.updated_at.asc(),
    "-updated_at": Saga.updated_at.desc(),
}
ORDERING_CHOICES = tuple(_ORDERING)


class SagaRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------------------ lookups
    def get(self, saga_id: uuid.UUID, *, lock: bool = False) -> Saga | None:
        stmt = select(Saga).where(Saga.id == saga_id)
        if lock:
            stmt = stmt.with_for_update()
        return self.session.scalars(stmt).first()

    def get_by_payment(self, payment_id: uuid.UUID, saga_type: SagaType, *, lock: bool = False) -> Saga | None:
        stmt = select(Saga).where(Saga.payment_id == payment_id, Saga.saga_type == str(saga_type))
        if lock:
            stmt = stmt.with_for_update()
        return self.session.scalars(stmt).first()

    def find_forward(self, payment_id: uuid.UUID, *, lock: bool = False) -> Saga | None:
        """The payment's TRANSFER / WITHDRAWAL / DEPOSIT saga. / Ödemenin ileri yönlü sagası."""
        stmt = select(Saga).where(Saga.payment_id == payment_id, Saga.saga_type != SagaType.REVERSAL.value)
        if lock:
            stmt = stmt.with_for_update()
        return self.session.scalars(stmt).first()

    def for_payment(self, payment_id: uuid.UUID, *, lock: bool = False) -> list[Saga]:
        """Forward saga first, then the reversal saga. / Önce ileri saga, sonra ters kayıt sagası."""
        stmt = (select(Saga).where(Saga.payment_id == payment_id)
                .order_by(case((Saga.saga_type == SagaType.REVERSAL.value, 1), else_=0), Saga.created_at))
        if lock:
            stmt = stmt.with_for_update()
        return list(self.session.scalars(stmt).all())

    # ------------------------------------------------------------------------------- writes
    def insert_if_absent(self, values: dict[str, Any]) -> bool:
        """Insert a saga unless one exists for (payment_id, saga_type) (INV-9). Returns True if inserted."""
        stmt = (pg_insert(Saga.__table__).values(**values)
                .on_conflict_do_nothing(constraint="uq_sagas_payment_id_saga_type")
                .returning(Saga.__table__.c.id))
        return self.session.execute(stmt).first() is not None

    def write_steps(self, saga_id: uuid.UUID, entries: Sequence[StepLogEntry], tracked_command_id: uuid.UUID | None,
                    now: datetime) -> None:
        """Append/close step-log rows. A closing status updates the open row of the same step.

        Adım kayıtlarını ekler/kapatır; kapatan durum aynı adımın açık satırını günceller.
        """
        for entry in entries:
            details = dict(entry.details)
            if entry.status in CLOSING_STEP_STATUSES:
                open_row = self.session.scalars(
                    select(SagaStepRecord)
                    .where(SagaStepRecord.saga_id == saga_id, SagaStepRecord.step == entry.step,
                           SagaStepRecord.status == StepStatus.STARTED.value, SagaStepRecord.finished_at.is_(None))
                    .order_by(SagaStepRecord.id.desc()).limit(1)
                ).first()
                if open_row is not None:
                    open_row.status = str(entry.status)
                    open_row.reply_event_id = entry.reply_event_id or open_row.reply_event_id
                    open_row.finished_at = now
                    open_row.details = {**(open_row.details or {}), **details}
                    continue
            self.session.add(SagaStepRecord(
                saga_id=saga_id, step=entry.step, service=entry.service, status=str(entry.status),
                command_id=tracked_command_id if entry.command else None, reply_event_id=entry.reply_event_id,
                details=details, started_at=now,
                finished_at=None if entry.status is StepStatus.STARTED else now,
            ))
        self.session.flush()

    # ------------------------------------------------------------------------------ recovery
    def due_ids(self, now: datetime, limit: int) -> list[uuid.UUID]:
        stmt = (select(Saga.id)
                .where(Saga.status.in_([s.value for s in TIMED_STATUSES]), Saga.next_retry_at <= now)
                .order_by(Saga.next_retry_at).limit(limit))
        return list(self.session.scalars(stmt).all())

    def lock_due(self, saga_id: uuid.UUID, now: datetime) -> Saga | None:
        stmt = (select(Saga)
                .where(Saga.id == saga_id, Saga.status.in_([s.value for s in TIMED_STATUSES]),
                       Saga.next_retry_at <= now)
                .with_for_update(skip_locked=True))
        return self.session.scalars(stmt).first()

    # ------------------------------------------------------------------------------- queries
    def search(self, filters: SagaFilters, *, offset: int, limit: int) -> tuple[list[Saga], int]:
        conditions = []
        if filters.status is not None:
            conditions.append(Saga.status == filters.status.value)
        if filters.saga_type is not None:
            conditions.append(Saga.saga_type == filters.saga_type.value)
        if filters.payment_id is not None:
            conditions.append(Saga.payment_id == filters.payment_id)
        if filters.date_from is not None:
            conditions.append(Saga.created_at >= filters.date_from)
        if filters.date_to is not None:
            conditions.append(Saga.created_at <= filters.date_to)
        total = self.session.scalar(select(func.count()).select_from(Saga).where(*conditions)) or 0
        rows = self.session.scalars(
            select(Saga).where(*conditions).order_by(_ORDERING[filters.ordering], Saga.id).offset(offset).limit(limit)
        ).all()
        return list(rows), int(total)

    def stats(self) -> dict[str, Any]:
        by_status = {s.value: 0 for s in SagaStatus}
        by_type = {t.value: 0 for t in SagaType}
        for status, saga_type, n in self.session.execute(
            select(Saga.status, Saga.saga_type, func.count()).group_by(Saga.status, Saga.saga_type)
        ).all():
            by_status[status] = by_status.get(status, 0) + int(n)
            by_type[saga_type] = by_type.get(saga_type, 0) + int(n)
        oldest_active = self.session.scalar(
            select(func.min(Saga.created_at)).where(Saga.status.in_([s.value for s in ACTIVE_STATUSES]))
        )
        return {
            "active": sum(by_status[s.value] for s in ACTIVE_STATUSES),
            "stuck": by_status[SagaStatus.STUCK.value],
            "awaiting_review": by_status[SagaStatus.AWAITING_REVIEW.value],
            "terminal": sum(by_status[s.value] for s in TERMINAL_STATUSES),
            "by_status": by_status,
            "by_type": by_type,
            "oldest_active_created_at": oldest_active,
        }

    def stuck(self, limit: int) -> tuple[list[Saga], int]:
        cond = Saga.status == SagaStatus.STUCK.value
        total = self.session.scalar(select(func.count()).select_from(Saga).where(cond)) or 0
        rows = self.session.scalars(select(Saga).where(cond).order_by(Saga.updated_at).limit(limit)).all()
        return list(rows), int(total)

    def counts_by_status(self) -> dict[str, int]:
        rows = self.session.execute(select(Saga.status, func.count()).group_by(Saga.status)).all()
        return {status: int(n) for status, n in rows}
