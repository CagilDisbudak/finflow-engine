"""Pydantic API schemas (docs/api.md §7). / API şemaları."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    template: str
    subject: str
    body: str
    subject_tr: str
    body_tr: str
    channel: str
    status: str
    payment_id: uuid.UUID | None = None
    read_at: datetime | None = None
    created_at: datetime


class UnreadCount(BaseModel):
    count: int
