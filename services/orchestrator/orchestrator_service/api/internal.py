"""Internal endpoints (``X-Internal-Token``; never routed by the gateway). / İç uç noktalar.

Used by reconciliation (stuck sagas) and service health views. / Mutabakat ve servis sağlığı tarafından kullanılır.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from orchestrator_service.api.deps import get_session, require_internal
from orchestrator_service.api.schemas import SagaStatsOut, SagaSummaryOut, StuckSagasOut
from orchestrator_service.db import messaging
from orchestrator_service.repositories import SagaRepository

router = APIRouter(prefix="/internal/v1", tags=["internal"], dependencies=[Depends(require_internal)])

DbSession = Annotated[Session, Depends(get_session)]


@router.get("/sagas/stuck", response_model=StuckSagasOut)
def stuck_sagas(session: DbSession, limit: Annotated[int, Query(ge=1, le=1000)] = 200) -> StuckSagasOut:
    rows, total = SagaRepository(session).stuck(limit)
    return StuckSagasOut(items=[SagaSummaryOut.model_validate(r) for r in rows], total=total)


@router.get("/sagas/stats", response_model=SagaStatsOut)
def internal_saga_stats(session: DbSession) -> SagaStatsOut:
    return SagaStatsOut(**SagaRepository(session).stats())


@router.get("/outbox/stats")
def outbox_stats(session: DbSession) -> dict[str, Any]:
    return messaging.stats(session)
