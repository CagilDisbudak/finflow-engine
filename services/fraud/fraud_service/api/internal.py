"""Internal endpoints (``X-Internal-Token``; never routed by the gateway). / Dahili uç noktalar."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from fraud_service.api.deps import get_session, require_internal
from fraud_service.db import messaging

router = APIRouter(tags=["internal"], dependencies=[Depends(require_internal)])


@router.get("/outbox/stats")
def outbox_stats(session: Annotated[Session, Depends(get_session)]) -> dict[str, Any]:
    return messaging.stats(session)
