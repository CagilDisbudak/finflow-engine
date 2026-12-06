"""FX positions and revaluation API. / Döviz pozisyonu ve kur değerlemesi API'si.

| Endpoint | Roles |
|---|---|
| ``GET /api/v1/ledger/fx/positions`` | OPERATOR, AUDITOR, ADMIN |
| ``GET /api/v1/ledger/fx/revaluations`` | OPERATOR, AUDITOR, ADMIN |
| ``POST /api/v1/ledger/fx/revaluations`` | OPERATOR, ADMIN |

Current rates come from the payment service's rate book (internal API). / Kurlar ödeme servisinden alınır.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import require_roles
from finflow_common.fx import BASE_CURRENCY, FX_REVALUATION_REF, validate_rates
from finflow_common.internal import InternalClient
from finflow_common.money import format_amount
from sqlalchemy.orm import Session

from ledger_service.api.deps import get_principal, get_session, require_trial_balance
from ledger_service.config import get_settings
from ledger_service.models import FxRevaluationRun
from ledger_service.services import fx_revaluation

router = APIRouter(prefix="/api/v1/ledger/fx", tags=["fx"])
require_revaluation = require_roles(get_principal, Role.OPERATOR, Role.ADMIN)


def fetch_rates() -> dict[str, Decimal]:
    """Current mid rates from the payment service. / Ödeme servisinden güncel orta kurlar."""
    settings = get_settings()
    client = InternalClient(settings.payment_service_url, settings.internal_api_token, name="payment-fx",
                            service=settings.service_name, timeout=3.0, attempts=2)
    try:
        data = client.get("/internal/v1/fx/rates")
    except Exception as exc:
        raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "FX rates unavailable (payment service)") from exc
    return validate_rates({code: Decimal(str(v)) for code, v in data["rates"].items()})


def get_fx_rates() -> dict[str, Decimal]:  # dependency (overridden in tests)
    return fetch_rates()


def run_view(run: FxRevaluationRun) -> dict[str, Any]:
    return {
        "id": str(run.id), "reference": run.reference, "run_at": run.run_at.isoformat(),
        "rates": run.rates, "positions": run.positions,
        "net_position_base": format_amount(run.net_position_base, BASE_CURRENCY),
        "previously_booked": format_amount(run.previously_booked, BASE_CURRENCY),
        "delta": format_amount(run.delta, BASE_CURRENCY),
        "entry_id": str(run.entry_id) if run.entry_id else None, "triggered_by": run.triggered_by,
        "base_currency": BASE_CURRENCY,
    }


@router.get("/positions", summary="FX positions in USD / USD cinsinden döviz pozisyonları")
def get_positions(
    _: Annotated[Principal, Depends(require_trial_balance)],
    session: Annotated[Session, Depends(get_session)],
    rates: Annotated[dict[str, Decimal], Depends(get_fx_rates)],
) -> dict[str, Any]:
    pos = fx_revaluation.positions(session, rates)
    net = sum((Decimal(p["base_value"]) for p in pos.values()), Decimal("0"))
    booked = fx_revaluation._balance(session, FX_REVALUATION_REF)
    return {"base_currency": BASE_CURRENCY, "rates": {c: f"{r:f}" for c, r in rates.items()}, "positions": pos,
            "net_position_base": format_amount(net), "booked_revaluation": format_amount(booked),
            "unbooked_delta": format_amount(net - booked)}


@router.get("/revaluations", summary="FX revaluation runs / Kur değerleme çalıştırmaları")
def list_revaluations(
    _: Annotated[Principal, Depends(require_trial_balance)],
    session: Annotated[Session, Depends(get_session)],
) -> dict[str, Any]:
    return {"items": [run_view(r) for r in fx_revaluation.recent_runs(session)]}


@router.post("/revaluations", status_code=201, summary="Run an FX revaluation now / Kur değerlemesini çalıştır")
def run_revaluation(
    principal: Annotated[Principal, Depends(require_revaluation)],
    session: Annotated[Session, Depends(get_session)],
    rates: Annotated[dict[str, Decimal], Depends(get_fx_rates)],
) -> dict[str, Any]:
    run = fx_revaluation.revalue(session, rates, triggered_by=f"{principal.role}:{principal.user_id}")
    session.commit()
    return run_view(run)
