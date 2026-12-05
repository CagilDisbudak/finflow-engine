"""Internal endpoints (``X-Internal-Token``, never routed by the gateway). / İç uç noktalar."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from notification_service.api.deps import get_session, require_internal_token
from notification_service.db import messaging

router = APIRouter(tags=["internal"], dependencies=[Depends(require_internal_token)])


@router.get("/outbox/stats")
def outbox_stats(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    return messaging.stats(session)
