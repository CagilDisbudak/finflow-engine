"""Runs scenarios as background asyncio tasks and persists their state. / Senaryoları arka planda çalıştırır.

* One run at a time (Redis lock) because faults are global. / Hatalar global olduğu için tek seferde bir çalıştırma.
* The run document (steps, verification) is saved to Redis after every step so any gateway replica can
  serve ``GET /admin/simulations/runs/{id}``. / Çalıştırma belgesi her adımdan sonra Redis'e yazılır.
* Faults are cleared again in ``finally`` (safety net) even if the scenario crashed or the gateway is
  shutting down. / Senaryo çökse veya gateway kapansa bile hatalar ``finally`` içinde yeniden temizlenir.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.logging import get_logger

from gateway_service.config import GatewaySettings
from gateway_service.metrics import SIMULATION_RUNS
from gateway_service.simulations.client import SimulationClient
from gateway_service.simulations.context import ScenarioContext, ScenarioError, Timing
from gateway_service.simulations.faults import FaultService
from gateway_service.simulations.scenarios import Scenario
from gateway_service.simulations.store import RunStore

log = get_logger(__name__)

ClientFactory = Callable[[str], SimulationClient]


def _now() -> str:
    return datetime.now(UTC).isoformat()


def timing_from_settings(settings: GatewaySettings) -> Timing:
    return Timing(
        scale=settings.simulation_time_scale,
        poll_interval=settings.simulation_poll_interval_seconds,
        payment_timeout=settings.simulation_payment_timeout_seconds,
        health_timeout=settings.simulation_health_timeout_seconds,
        fault_ttl=settings.simulation_fault_ttl_seconds,
        fault_propagation=settings.simulation_fault_propagation_seconds,
    )


class SimulationRunner:
    def __init__(
        self,
        settings: GatewaySettings,
        store: RunStore,
        faults: FaultService,
        client_factory: ClientFactory,
        timing: Timing,
    ) -> None:
        self.settings = settings
        self.store = store
        self.faults = faults
        self.client_factory = client_factory
        self.timing = timing
        self.tasks: set[asyncio.Task[None]] = set()

    async def start(self, scenario: Scenario, *, admin_token: str, principal: Principal) -> dict[str, Any]:
        run_id = str(uuid.uuid4())
        lock_ttl = int(self.settings.simulation_run_timeout_seconds) + 120
        try:
            acquired = await self.store.acquire_lock(run_id, lock_ttl)
            holder = None if acquired else await self.store.lock_holder()
        except Exception as exc:  # noqa: BLE001
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Simulation store (Redis) unavailable") from exc
        if not acquired:
            raise ApiError(ErrorCode.CONFLICT, "Another simulation is already running", details={"run_id": holder})
        run: dict[str, Any] = {
            "run_id": run_id,
            "scenario_id": scenario.id,
            "name": scenario.name,
            "name_tr": scenario.name_tr,
            "status": "RUNNING",
            "started_at": _now(),
            "started_ts": time.time(),
            "finished_at": None,
            "duration_ms": None,
            "started_by": str(principal.user_id),
            "steps": [],
            "verification": None,
            "error": None,
        }
        try:
            await self.store.save(run)
        except Exception as exc:  # noqa: BLE001
            await self._release(run_id)
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Simulation store (Redis) unavailable") from exc
        task = asyncio.create_task(self._execute(run, scenario, admin_token), name=f"simulation-{run_id}")
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        log.info("simulation_started", run_id=run_id, scenario=scenario.id, actor=str(principal.user_id))
        return run

    async def _persist(self, run: dict[str, Any]) -> None:
        try:
            await self.store.save(run)
        except Exception as exc:  # noqa: BLE001 - persistence is best effort / kalıcılık en iyi çaba
            log.warning("simulation_persist_failed", run_id=run["run_id"], error=str(exc))

    async def _release(self, run_id: str) -> None:
        try:
            await self.store.release_lock(run_id)
        except Exception as exc:  # noqa: BLE001
            log.warning("simulation_lock_release_failed", run_id=run_id, error=str(exc))

    async def _execute(self, run: dict[str, Any], scenario: Scenario, admin_token: str) -> None:
        client = self.client_factory(run["run_id"])
        ctx = ScenarioContext(
            run=run,
            client=client,
            admin_token=admin_token,
            timing=self.timing,
            email_domain=self.settings.simulation_email_domain,
            persist=lambda: self._persist(run),
            fallback_faults=self.faults,
        )
        started = time.monotonic()
        error: dict[str, str] | None = None
        cancelled = False
        limit = self.settings.simulation_run_timeout_seconds
        try:
            await ctx.step(
                f"Scenario '{scenario.name}' started", f"'{scenario.name_tr}' senaryosu başladı", scenario=scenario.id
            )
            async with asyncio.timeout(limit):
                if scenario.pin_fraud_approve:
                    await ctx.pin_fraud_approve()
                await scenario.run(ctx)
        except ScenarioError as exc:
            error = {"message": exc.message, "message_tr": exc.message_tr}
            await ctx.step(exc.message, exc.message_tr, "ERROR", **exc.data)
        except TimeoutError:
            error = {
                "message": f"Scenario timed out after {limit:g} s",
                "message_tr": f"Senaryo {limit:g} sn içinde tamamlanmadı (zaman aşımı)",
            }
            await ctx.step(error["message"], error["message_tr"], "ERROR")
        except asyncio.CancelledError:
            cancelled = True
            error = {
                "message": "Run cancelled (gateway shutting down)",
                "message_tr": "Çalıştırma iptal edildi (gateway kapanıyor)",
            }
            await ctx.step(error["message"], error["message_tr"], "ERROR")
        except Exception as exc:  # noqa: BLE001
            log.exception("simulation_crashed", run_id=run["run_id"], scenario=scenario.id)
            error = {
                "message": f"Unexpected error: {exc.__class__.__name__}: {exc}",
                "message_tr": f"Beklenmeyen hata: {exc.__class__.__name__}: {exc}",
            }
            await ctx.step(error["message"], error["message_tr"], "ERROR")
        finally:
            try:
                await ctx.clear_faults(include_pinned=True)  # safety net / güvenlik ağı
            except Exception as exc:  # noqa: BLE001
                log.error("simulation_final_clear_failed", run_id=run["run_id"], error=str(exc))
            verification = ctx.verification()
            if error is not None:
                verification["passed"] = False
                verification["error"] = error
            status = "PASSED" if verification["passed"] else "FAILED"
            run.update(
                status=status,
                finished_at=_now(),
                duration_ms=round((time.monotonic() - started) * 1000),
                verification=verification,
                error=error,
            )
            if status == "PASSED":
                await ctx.step(
                    "Scenario PASSED: all verification checks succeeded",
                    "Senaryo BAŞARILI: tüm doğrulama kontrolleri geçti",
                    "SUCCESS",
                )
            else:
                await ctx.step(
                    "Scenario FAILED – see the verification block",
                    "Senaryo BAŞARISIZ – doğrulama bölümüne bakın",
                    "ERROR",
                )
            await self._release(run["run_id"])
            await client.aclose()
            SIMULATION_RUNS.labels(scenario.id, status).inc()
            log.info("simulation_finished", run_id=run["run_id"], scenario=scenario.id, status=status)
        if cancelled:
            raise asyncio.CancelledError()

    async def shutdown(self, timeout: float = 10.0) -> None:
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
