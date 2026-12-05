"""Response schemas of the saga API (docs/api.md §4). / Saga API yanıt şemaları."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class SagaStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    step: str
    service: str | None
    status: str
    command_id: uuid.UUID | None
    reply_event_id: uuid.UUID | None
    details: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None


class SagaSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    payment_id: uuid.UUID
    saga_type: str
    payment_type: str
    status: str
    current_step: str
    attempts: int
    next_retry_at: datetime | None
    failure_code: str | None
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None


class SagaOut(SagaSummaryOut):
    steps: list[SagaStepOut]


class SagaItemsOut(BaseModel):
    items: list[SagaOut]


class SagaStatsOut(BaseModel):
    active: int
    stuck: int
    awaiting_review: int
    terminal: int
    by_status: dict[str, int]
    by_type: dict[str, int]
    oldest_active_created_at: datetime | None


class StuckSagasOut(BaseModel):
    items: list[SagaSummaryOut]
    total: int
