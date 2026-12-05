"""Data access for notifications (repository pattern). / Bildirimler için veri erişimi (repository deseni)."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from notification_service.models import CHANNEL_IN_APP, Notification


def insert_if_absent(session: Session, values: dict[str, Any]) -> uuid.UUID | None:
    """Insert one row; ``None`` when (event_id, channel) already exists. / Varsa ``None`` döner (idempotent)."""
    table = Notification.__table__
    stmt = (
        insert(table)
        .values(**values)
        .on_conflict_do_nothing(index_elements=["event_id", "channel"])
        .returning(table.c.id)
    )
    row = session.execute(stmt).first()
    return row[0] if row is not None else None


def get_owned(session: Session, notification_id: uuid.UUID, customer_id: uuid.UUID,
              *, for_update: bool = False) -> Notification | None:
    """Object-level authorization: only the owner's row is returned. / Yalnızca sahibinin satırı döner."""
    stmt = select(Notification).where(Notification.id == notification_id, Notification.customer_id == customer_id)
    if for_update:
        stmt = stmt.with_for_update()
    return session.execute(stmt).scalar_one_or_none()


def list_owned(
    session: Session,
    customer_id: uuid.UUID,
    *,
    channel: str | None = None,
    unread: bool | None = None,
    offset: int = 0,
    limit: int = 20,
) -> tuple[Sequence[Notification], int]:
    conditions = [Notification.customer_id == customer_id]
    if channel:
        conditions.append(Notification.channel == channel)
    if unread is True:
        conditions.append(Notification.read_at.is_(None))
    elif unread is False:
        conditions.append(Notification.read_at.is_not(None))
    total = session.execute(select(func.count()).select_from(Notification).where(*conditions)).scalar_one()
    items = (
        session.execute(
            select(Notification)
            .where(*conditions)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset(offset)
            .limit(limit)
        )
        .scalars()
        .all()
    )
    return items, int(total)


def unread_count(session: Session, customer_id: uuid.UUID) -> int:
    stmt = select(func.count()).select_from(Notification).where(
        Notification.customer_id == customer_id,
        Notification.channel == CHANNEL_IN_APP,
        Notification.read_at.is_(None),
    )
    return int(session.execute(stmt).scalar_one())


def mark_read(session: Session, notification_id: uuid.UUID, at: datetime) -> None:
    """Set ``read_at`` only once (idempotent). / ``read_at`` yalnızca bir kez atanır."""
    session.execute(
        update(Notification)
        .where(Notification.id == notification_id, Notification.read_at.is_(None))
        .values(read_at=at)
    )
