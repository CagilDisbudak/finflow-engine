"""Failure simulation API (ADMIN only, requires ``CHAOS_ENABLED=true``). / Hata simülasyonu API'si (yalnızca ADMIN).

Endpoints / Uç noktalar (docs/api.md §9):
* ``GET    /api/v1/admin/simulations``                 – scenarios, active faults, known faults
* ``POST   /api/v1/admin/simulations/faults``          – set a fault (TTL)
* ``DELETE /api/v1/admin/simulations/faults``          – clear faults (optionally by service / fault)
* ``POST   /api/v1/admin/simulations/{id}/run``        – start a scenario → 202 ``{"run_id"}``
* ``GET    /api/v1/admin/simulations/runs``            – recent runs
* ``GET    /api/v1/admin/simulations/runs/{run_id}``   – run with steps and verification
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from finflow_common.auth.principal import Principal
from finflow_common.auth.tokens import bearer_token
from finflow_common.chaos import KNOWN_FAULTS
from finflow_common.errors import NotFound, PermissionDenied
from finflow_common.events.schemas import Role
from finflow_common.logging import get_logger
from pydantic import BaseModel, Field, field_validator

from gateway_service.deps import get_runtime, require_roles
from gateway_service.simulations.faults import CHAOS_SERVICES
from gateway_service.simulations.scenarios import SCENARIOS

log = get_logger(__name__)
router = APIRouter(prefix="/api/v1/admin/simulations", tags=["simulations"])

CHAOS_DISABLED_MESSAGE = (
    "Failure simulation is disabled. Set CHAOS_ENABLED=true (demo environments only) to enable it. / "
    "Hata simülasyonu devre dışı. Etkinleştirmek için CHAOS_ENABLED=true ayarlayın (yalnızca demo ortamı)."
)
_admin = require_roles(Role.ADMIN)


def simulation_admin(request: Request) -> Principal:
    """ADMIN role first (403 for others), then the chaos switch (403 with explanation)."""
    principal = _admin(request)
    if not get_runtime(request).settings.chaos_enabled:
        raise PermissionDenied(CHAOS_DISABLED_MESSAGE)
    return principal


class FaultIn(BaseModel):
    service: str = Field(examples=["ledger"])
    fault: str = Field(examples=["unavailable"])
    value: str = Field("1", examples=["1", "3000", "REJECT"])
    ttl_seconds: int = Field(300, ge=1, le=86_400)

    @field_validator("value", mode="before")
    @classmethod
    def _coerce(cls, v: Any) -> str:
        return str(v) if v is not None else "1"


@router.get("", summary="Scenarios and active faults / Senaryolar ve aktif hatalar")
async def list_simulations(request: Request, _: Principal = Depends(simulation_admin)) -> dict[str, Any]:
    runtime = get_runtime(request)
    return {
        "scenarios": [s.public() for s in SCENARIOS.values()],
        "active_faults": await runtime.faults.list_active(),
        "known_faults": KNOWN_FAULTS,
        "services": list(CHAOS_SERVICES),
    }


@router.post("/faults", status_code=201, summary="Inject a fault / Hata ekle")
async def set_fault(
    body: FaultIn, request: Request, principal: Principal = Depends(simulation_admin)
) -> dict[str, Any]:
    fault = await get_runtime(request).faults.set(body.service, body.fault, body.value, body.ttl_seconds)
    log.warning("chaos_fault_set", actor=str(principal.user_id), **fault)
    return fault


@router.delete("/faults", summary="Clear faults / Hataları temizle")
async def clear_faults(
    request: Request,
    service: str | None = Query(None),
    fault: str | None = Query(None),
    principal: Principal = Depends(simulation_admin),
) -> dict[str, Any]:
    cleared = await get_runtime(request).faults.clear(service or None, fault or None)
    log.warning("chaos_fault_cleared", actor=str(principal.user_id), service=service, fault=fault, cleared=cleared)
    return {"cleared": cleared, "service": service, "fault": fault}


@router.get("/runs", summary="Recent runs / Son çalıştırmalar")
async def list_runs(
    request: Request, limit: int = Query(20, ge=1, le=100), _: Principal = Depends(simulation_admin)
) -> dict[str, Any]:
    return {"items": await get_runtime(request).runs.list(limit)}


@router.get("/runs/{run_id}", summary="Run details / Çalıştırma ayrıntısı")
async def get_run(run_id: str, request: Request, _: Principal = Depends(simulation_admin)) -> dict[str, Any]:
    run = await get_runtime(request).runs.get(run_id)
    if run is None:
        raise NotFound("Simulation run")
    return run


@router.post("/{scenario_id}/run", status_code=202, summary="Run a scenario / Senaryo çalıştır")
async def run_scenario(
    scenario_id: str, request: Request, principal: Principal = Depends(simulation_admin)
) -> dict[str, Any]:
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        raise NotFound("Scenario")
    token = bearer_token(request.headers.get("authorization"))
    run = await get_runtime(request).runner.start(scenario, admin_token=token, principal=principal)
    return {"run_id": run["run_id"], "scenario_id": scenario.id, "status": run["status"]}
