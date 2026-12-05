"""ORM models of the orchestrator database (ARCHITECTURE §9). / Orkestratör veritabanı ORM modelleri.

* ``sagas`` – one row per (payment_id, saga_type) (INV-9), optimistic ``version`` column, the last
  awaited command (type + payload) so the recovery loop can re-send it verbatim.
  Her (payment_id, saga_type) için tek satır (INV-9), iyimser ``version`` sütunu ve kurtarma döngüsünün
  aynen yeniden gönderebilmesi için son beklenen komut (tip + içerik).
* ``saga_steps`` – step timeline (STARTED → SUCCEEDED/FAILED/COMPENSATED, RETRIED, IGNORED, …).
  Adım zaman çizelgesi.
* ``outbox_messages`` / ``processed_events`` – shared messaging tables (``db.messaging``).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from finflow_common.events.schemas import PaymentType, SagaStatus, SagaType
from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from orchestrator_service.db import Base
from orchestrator_service.domain.model import StepStatus

JsonType = JSON().with_variant(JSONB(), "postgresql")


def _in_list(column: str, values: list[str]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


SAGA_STATUS_VALUES = [s.value for s in SagaStatus]
SAGA_TYPE_VALUES = [t.value for t in SagaType]
PAYMENT_TYPE_VALUES = [t.value for t in PaymentType]
STEP_STATUS_VALUES = [s.value for s in StepStatus]


class Saga(Base):
    __tablename__ = "sagas"
    __table_args__ = (
        UniqueConstraint("payment_id", "saga_type", name="uq_sagas_payment_id_saga_type"),
        CheckConstraint(_in_list("status", SAGA_STATUS_VALUES), name="status_valid"),
        CheckConstraint(_in_list("saga_type", SAGA_TYPE_VALUES), name="saga_type_valid"),
        CheckConstraint(_in_list("payment_type", PAYMENT_TYPE_VALUES), name="payment_type_valid"),
        CheckConstraint("attempts >= 0", name="attempts_non_negative"),
        Index("ix_sagas_retry_due", "next_retry_at",
              postgresql_where=text("status IN ('RUNNING', 'COMPENSATING')")),
        Index("ix_sagas_status_created_at", "status", "created_at"),
        Index("ix_sagas_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    saga_type: Mapped[str] = mapped_column(String(20), nullable=False)
    payment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    current_step: Mapped[str] = mapped_column(String(40), nullable=False)
    context: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    last_command_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    last_command_type: Mapped[str | None] = mapped_column(String(100))
    last_command_payload: Mapped[dict[str, Any] | None] = mapped_column(JsonType)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    steps: Mapped[list[SagaStepRecord]] = relationship(
        back_populates="saga", order_by="SagaStepRecord.id", lazy="selectin", passive_deletes=True
    )

    # Optimistic concurrency: every UPDATE is "… WHERE version = :old" and increments it.
    # İyimser eşzamanlılık: her UPDATE sürüm kontrolü yapar ve sürümü artırır.
    __mapper_args__ = {"version_id_col": version}  # noqa: RUF012


class SagaStepRecord(Base):
    __tablename__ = "saga_steps"
    __table_args__ = (
        CheckConstraint(_in_list("status", STEP_STATUS_VALUES), name="status_valid"),
        Index("ix_saga_steps_saga_id_id", "saga_id", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    saga_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("sagas.id", ondelete="CASCADE"), nullable=False)
    step: Mapped[str] = mapped_column(String(40), nullable=False)
    service: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    command_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    reply_event_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    details: Mapped[dict[str, Any]] = mapped_column(JsonType, nullable=False, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    saga: Mapped[Saga] = relationship(back_populates="steps")
