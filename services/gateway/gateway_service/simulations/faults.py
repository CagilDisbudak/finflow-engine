"""Fault flag management on top of ``finflow_common.chaos.ChaosController``.

``finflow_common.chaos.ChaosController`` üzerinde hata bayrağı yönetimi.

The controller uses a synchronous Redis client, so every call runs in a worker thread.
Denetleyici senkron Redis istemcisi kullanır; bu yüzden her çağrı ayrı iş parçacığında çalışır.
"""

from __future__ import annotations

from typing import Any

import anyio
from finflow_common.chaos import KNOWN_FAULTS, ChaosController
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.logging import get_logger

log = get_logger(__name__)

# Services whose ``Chaos`` reader honours the flags (the gateway itself never reads them).
# Bayrakları okuyan servisler (gateway bayrakları okumaz).
CHAOS_SERVICES: tuple[str, ...] = (
    "identity",
    "account",
    "payment",
    "orchestrator",
    "ledger",
    "fraud",
    "notification",
    "reporting",
)
NUMERIC_FAULTS = frozenset({"delay_ms", "outbox_delay_ms"})
FRAUD_DECISIONS = frozenset({"APPROVE", "REVIEW", "REJECT"})
MAX_DELAY_MS = 60_000


def validate_fault(service: str | None, fault: str | None, value: Any = None, *, require_value: bool = False) -> str:
    """Validate and normalise a fault definition; returns the value as string (``ApiError`` 400 on error)."""
    if service is not None and service not in CHAOS_SERVICES:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR,
            f"Unknown service '{service}'",
            details={"allowed_services": list(CHAOS_SERVICES)},
        )
    if fault is not None and fault not in KNOWN_FAULTS:
        raise ApiError(
            ErrorCode.VALIDATION_ERROR, f"Unknown fault '{fault}'", details={"known_faults": sorted(KNOWN_FAULTS)}
        )
    if not require_value:
        return ""
    text = str(value).strip() if value is not None else ""
    if fault in NUMERIC_FAULTS:
        if not text.isdigit() or not 0 < int(text) <= MAX_DELAY_MS:
            raise ApiError(ErrorCode.VALIDATION_ERROR, f"{fault} must be an integer between 1 and {MAX_DELAY_MS}")
    elif fault == "force_fraud_decision":
        text = text.upper()
        if text not in FRAUD_DECISIONS:
            raise ApiError(ErrorCode.VALIDATION_ERROR, "force_fraud_decision must be APPROVE, REVIEW or REJECT")
    elif not text:
        text = "1"
    return text


class FaultService:
    def __init__(self, redis_client: Any) -> None:
        self.controller = ChaosController(redis_client)

    async def _run(self, fn: Any, *args: Any) -> Any:
        try:
            return await anyio.to_thread.run_sync(fn, *args)
        except ApiError:
            raise
        except Exception as exc:  # noqa: BLE001 - Redis errors → 503
            log.warning("fault_store_unavailable", error=f"{exc.__class__.__name__}: {exc}")
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Fault store (Redis) unavailable") from exc

    async def set(self, service: str, fault: str, value: Any, ttl_seconds: int) -> dict[str, Any]:
        normalized = validate_fault(service, fault, value, require_value=True)
        await self._run(self.controller.set, service, fault, normalized, ttl_seconds)
        return {"service": service, "fault": fault, "value": normalized, "ttl_seconds": ttl_seconds}

    async def clear(self, service: str | None = None, fault: str | None = None) -> int:
        validate_fault(service, fault)
        return int(await self._run(self.controller.clear, service, fault))

    async def list_active(self) -> list[dict[str, Any]]:
        return list(await self._run(self.controller.list_active))
