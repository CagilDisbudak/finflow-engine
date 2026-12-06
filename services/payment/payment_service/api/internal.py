"""Internal API (``/internal/v1``, ``X-Internal-Token``; never routed by the gateway).

İç API (``X-Internal-Token`` gerektirir; gateway üzerinden yönlendirilmez).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from finflow_common.errors import ApiError, ErrorCode
from payment_service.api.deps import get_queries, internal_auth
from payment_service.services.internal_queries import InternalQueries

router = APIRouter(prefix="/internal/v1", tags=["internal"], dependencies=[Depends(internal_auth)])

Queries = Annotated[InternalQueries, Depends(get_queries)]


@router.get("/fx/rates")
def fx_rates(request: Request) -> dict[str, Any]:
    """Current mid rates for the ledger's FX revaluation. / Defterin kur değerlemesi için güncel orta kurlar."""
    return request.app.state.payments.fx_rates()


@router.get("/payments/pending")
def pending_payments(queries: Queries,
                     older_than_seconds: Annotated[int, Query(ge=0, le=30 * 24 * 3600)] = 300,
                     limit: Annotated[int, Query(ge=1, le=5000)] = 500) -> dict[str, Any]:
    """Non-terminal payments older than N seconds (reconciliation). / N saniyeden eski bekleyen ödemeler."""
    items = queries.pending(older_than_seconds, limit)
    return {"items": items, "count": len(items), "older_than_seconds": older_than_seconds}


@router.get("/payments/completed")
def completed_payments(queries: Queries, since: str | None = None,
                       limit: Annotated[int, Query(ge=1, le=10000)] = 1000) -> dict[str, Any]:
    """Completed payments (incl. later reversed) with their ledger reference. / Tamamlanan ödemeler."""
    since_dt: datetime | None = None
    if since:
        try:
            since_dt = datetime.fromisoformat(since.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "since must be an ISO-8601 datetime") from exc
        if since_dt.tzinfo is None:
            since_dt = since_dt.replace(tzinfo=UTC)
    return {"items": queries.completed(since_dt, limit)}


@router.get("/outbox/stats")
def outbox_stats(queries: Queries) -> dict[str, Any]:
    """``{"service","pending","failed","published","oldest_pending_age_seconds"}``."""
    return queries.outbox_stats()
