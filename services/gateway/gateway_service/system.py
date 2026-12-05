"""Gateway-owned system endpoints: aggregated health, outbox backlog, platform info.

Gateway'e ait sistem uç noktaları: birleşik sağlık durumu, outbox birikimi, platform bilgisi.

All upstream calls run in parallel with short timeouts and never go through the circuit breakers, so the
health page can show recovery while a circuit is still open. Failures are reported per service instead
of failing the whole response. / Tüm çağrılar paralel ve kısa zaman aşımıyla yapılır; devre kesicilerden
geçmez. Hatalar tüm yanıtı bozmaz, servis bazında raporlanır.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import UTC, datetime
from typing import Any

import httpx
from fastapi import APIRouter, Depends
from finflow_common.auth.principal import Principal
from finflow_common.context import CORRELATION_HEADER, get_correlation_id

from gateway_service.deps import STAFF_HEALTH_ROLES, get_runtime, require_roles
from gateway_service.runtime import GatewayRuntime
from gateway_service.upstreams import Upstream

router = APIRouter(prefix="/api/v1/system", tags=["system"])


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _error_text(exc: BaseException) -> str:
    text = str(exc)
    return f"{exc.__class__.__name__}: {text}" if text else exc.__class__.__name__


async def check_upstream(runtime: GatewayRuntime, upstream: Upstream) -> dict[str, Any]:
    started = time.perf_counter()
    item: dict[str, Any] = {
        "name": upstream.name,
        "url": upstream.base_url,
        "status": "down",
        "latency_ms": None,
        "http_status": None,
        "checks": {},
        "circuit": str(upstream.breaker.state),
        "error": None,
    }
    try:
        resp = await runtime.http.get(
            f"{upstream.base_url}/health/ready",
            headers={CORRELATION_HEADER: get_correlation_id()},
            timeout=runtime.settings.health_timeout_seconds,
        )
        item["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        item["http_status"] = resp.status_code
        try:
            body = resp.json()
        except ValueError:
            body = {}
        item["checks"] = body.get("checks", {}) if isinstance(body, dict) else {}
        if resp.status_code == 200:
            item["status"] = "ok"
        elif resp.status_code == 503:
            item["status"] = "degraded"
        else:
            item["status"] = "down"
            item["error"] = f"HTTP {resp.status_code}"
    except httpx.HTTPError as exc:
        item["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        item["error"] = _error_text(exc)
    return item


async def check_redis(runtime: GatewayRuntime) -> tuple[str, dict[str, Any]]:
    started = time.perf_counter()
    try:
        await asyncio.wait_for(runtime.redis.ping(), timeout=runtime.settings.health_timeout_seconds)
        return "ok", {"latency_ms": round((time.perf_counter() - started) * 1000, 2)}
    except Exception as exc:  # noqa: BLE001
        return "error", {"error": _error_text(exc)}


async def check_kafka(runtime: GatewayRuntime) -> tuple[str, dict[str, Any]]:
    """TCP reachability of the bootstrap brokers (the gateway has no Kafka client).

    Bootstrap broker'larına TCP erişimi (gateway'de Kafka istemcisi yoktur).
    """
    errors: list[str] = []
    for server in [s.strip() for s in runtime.settings.kafka_bootstrap_servers.split(",") if s.strip()]:
        host, _, port = server.rpartition(":")
        started = time.perf_counter()
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host or server, int(port or 9092)),
                timeout=runtime.settings.health_timeout_seconds,
            )
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
            return "ok", {"broker": server, "latency_ms": round((time.perf_counter() - started) * 1000, 2)}
        except (OSError, TimeoutError, ValueError) as exc:
            errors.append(f"{server}: {_error_text(exc)}")
    return "error", {"errors": errors}


@router.get("/health", summary="Aggregated service health / Birleşik servis sağlığı")
async def system_health(
    runtime: GatewayRuntime = Depends(get_runtime),
    _: Principal = Depends(require_roles(*STAFF_HEALTH_ROLES)),
) -> dict[str, Any]:
    services, (redis_status, redis_info), (kafka_status, kafka_info) = await asyncio.gather(
        asyncio.gather(*(check_upstream(runtime, u) for u in runtime.registry)),
        check_redis(runtime),
        check_kafka(runtime),
    )
    healthy = all(s["status"] == "ok" for s in services) and redis_status == "ok" and kafka_status == "ok"
    return {
        "status": "ok" if healthy else "degraded",
        "services": list(services),
        "infrastructure": {"redis": redis_status, "kafka": kafka_status},
        "infrastructure_details": {"redis": redis_info, "kafka": kafka_info},
        "generated_at": _now(),
    }


async def fetch_outbox(runtime: GatewayRuntime, upstream: Upstream) -> dict[str, Any]:
    item: dict[str, Any] = {
        "service": upstream.name,
        "pending": None,
        "failed": None,
        "published": None,
        "oldest_pending_age_seconds": None,
        "status": "error",
        "error": None,
    }
    try:
        resp = await runtime.http.get(
            f"{upstream.base_url}/internal/v1/outbox/stats",
            headers={"X-Internal-Token": runtime.settings.internal_api_token, CORRELATION_HEADER: get_correlation_id()},
            timeout=runtime.settings.outbox_timeout_seconds,
        )
        if resp.status_code != 200:
            item["error"] = f"HTTP {resp.status_code}"
            return item
        body = resp.json()
        for key in ("pending", "failed", "published", "oldest_pending_age_seconds"):
            item[key] = body.get(key)
        item["producer"] = body.get("service")
        item["status"] = "ok"
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        item["error"] = _error_text(exc)
    return item


@router.get("/outbox", summary="Outbox backlog per service / Servis bazında outbox birikimi")
async def system_outbox(
    runtime: GatewayRuntime = Depends(get_runtime),
    _: Principal = Depends(require_roles(*STAFF_HEALTH_ROLES)),
) -> dict[str, Any]:
    items = await asyncio.gather(*(fetch_outbox(runtime, u) for u in runtime.registry))
    total = sum(int(i["pending"]) for i in items if isinstance(i.get("pending"), int))
    return {"items": list(items), "total_pending": total, "generated_at": _now()}


@router.get("/info", summary="Platform info (public) / Platform bilgisi (herkese açık)")
async def system_info(runtime: GatewayRuntime = Depends(get_runtime)) -> dict[str, Any]:
    return {
        "name": "FinFlow",
        "version": runtime.settings.app_version,
        "environment": runtime.settings.environment,
        "educational_simulation": True,
        "chaos_enabled": runtime.settings.chaos_enabled,
    }
