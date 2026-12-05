"""Public notification endpoints – own notifications only. / Genel bildirim uç noktaları – yalnızca kendi bildirimleri.

Object-level rule: a principal sees only rows whose ``customer_id`` equals the token ``sub``; any other id
returns ``404`` (no existence leak). / Başkasına ait kayıtlar ``404`` döner.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from finflow_common.auth.principal import Principal
from finflow_common.errors import NotFound
from finflow_common.fastapi_support import Page, PageParams, page_params
from notification_service.api.deps import get_principal, get_session
from notification_service.api.schemas import NotificationOut, UnreadCount
from notification_service.services import notifications as service

router = APIRouter(tags=["notifications"])

SessionDep = Annotated[Session, Depends(get_session)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]


@router.get("", response_model=Page[NotificationOut])
def list_notifications(
    session: SessionDep,
    principal: PrincipalDep,
    paging: Annotated[PageParams, Depends(page_params)],
    channel: Annotated[Literal["IN_APP", "EMAIL"] | None, Query()] = None,
    unread: Annotated[bool | None, Query()] = None,
) -> Page[NotificationOut]:
    items, total = service.list_notifications(
        session, principal.user_id, channel=channel, unread=unread, offset=paging.offset, limit=paging.page_size
    )
    return Page[NotificationOut].build(
        [NotificationOut.model_validate(n) for n in items], paging.page, paging.page_size, total
    )


@router.get("/unread-count", response_model=UnreadCount)
def unread_count(session: SessionDep, principal: PrincipalDep) -> UnreadCount:
    return UnreadCount(count=service.unread_count(session, principal.user_id))


@router.post("/{notification_id}/read", response_model=NotificationOut)
def mark_read(notification_id: uuid.UUID, session: SessionDep, principal: PrincipalDep) -> NotificationOut:
    with session.begin():
        notification = service.mark_read(session, notification_id, principal.user_id)
        if notification is None:
            raise NotFound("Notification")
        return NotificationOut.model_validate(notification)
