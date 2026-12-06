"""Internal API (``/internal/v1``, ``X-Internal-Token``; never routed by the gateway).

İç API (``/internal/v1``, ``X-Internal-Token``; gateway tarafından asla yönlendirilmez).
Used by reconciliation (reporting service) and the gateway's outbox overview.
Mutabakat (raporlama servisi) ve gateway'in outbox görünümü tarafından kullanılır.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ledger_service.api.deps import get_session, get_shard_sessions, get_snapshot_shard_sessions, require_internal
from ledger_service.api.schemas import (
    BalancesOut,
    OutboxStatsOut,
    ReferencesCheckIn,
    ReferencesCheckOut,
    TrialBalanceOut,
)
from ledger_service.db import messaging
from ledger_service.services import queries

router = APIRouter(prefix="/internal/v1", tags=["internal"], dependencies=[Depends(require_internal)])


@router.get("/trial-balance", response_model=TrialBalanceOut)
def trial_balance(session: Annotated[dict[int, Session], Depends(get_snapshot_shard_sessions)]) -> TrialBalanceOut:
    return queries.trial_balance(session)


@router.get("/balances", response_model=BalancesOut)
def balances(
    session: Annotated[dict[int, Session], Depends(get_snapshot_shard_sessions)],
    page: Annotated[int | None, Query(ge=1, le=100_000)] = None,
    page_size: Annotated[int | None, Query(ge=1, le=1000)] = None,
) -> BalancesOut:
    """Stored vs. recomputed balance of every ledger account (all accounts unless paginated).

    Her defter hesabının saklanan ve satırlardan yeniden hesaplanan bakiyesi.
    """
    if page_size is None:
        return queries.balances_report(session)
    return queries.balances_report(session, offset=((page or 1) - 1) * page_size, limit=page_size)


@router.post("/references/check", response_model=ReferencesCheckOut)
def check_references(body: ReferencesCheckIn,
                     session: Annotated[dict[int, Session], Depends(get_shard_sessions)]) -> ReferencesCheckOut:
    return ReferencesCheckOut(missing=queries.missing_references(session, body.references))


@router.get("/outbox/stats", response_model=OutboxStatsOut)
def outbox_stats(session: Annotated[Session, Depends(get_session)]) -> OutboxStatsOut:
    return OutboxStatsOut(**messaging.stats(session))
