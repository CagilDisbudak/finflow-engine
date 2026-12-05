"""SQLAlchemy ORM models of the notification database. / Bildirim veritabanının ORM modelleri.

One row per (request event, channel): ``UNIQUE(event_id, channel)`` makes processing idempotent.
Her (istek olayı, kanal) için bir satır: ``UNIQUE(event_id, channel)`` işlemeyi idempotent yapar.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, UniqueConstraint, Uuid, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from notification_service.db import Base

CHANNEL_IN_APP = "IN_APP"
CHANNEL_EMAIL = "EMAIL"
SUPPORTED_CHANNELS = (CHANNEL_IN_APP, CHANNEL_EMAIL)

STATUS_DELIVERED = "DELIVERED"  # in-app: stored and visible / uygulama içi: saklandı ve görünür
STATUS_SENT = "SENT"  # e-mail: simulated send (logged) / e-posta: simüle gönderim (loglandı)


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("event_id", "channel", name="uq_notifications_event_channel"),
        CheckConstraint("channel IN ('IN_APP','EMAIL')", name="ck_notifications_channel"),
        Index("ix_notifications_customer_created", "customer_id", "created_at"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    event_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    template: Mapped[str] = mapped_column(String(40), nullable=False)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    subject_tr: Mapped[str] = mapped_column(Text, nullable=False)
    body_tr: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    recipient: Mapped[str | None] = mapped_column(String(320))
    params: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
