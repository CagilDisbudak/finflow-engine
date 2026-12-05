"""Gateway-owned system endpoints: health, outbox, info. / Gateway sistem uç noktaları."""

from __future__ import annotations

import httpx
import pytest

from tests.conftest import INTERNAL_TOKEN, Recorder, auth, requires_redis, running_gateway


def platform(request: httpx.Request, body: bytes) -> httpx.Response | Exception:
    host = request.url.host.split(".")[0]
    if request.url.path == "/health/ready":
        if host == "ledger":
            return httpx.ConnectError("connection refused")
        if host == "fraud":
            return httpx.Response(503, json={"status": "degraded", "checks": {"database": "error: OperationalError"}})
        if host == "notification":
            return httpx.Response(500, text="boom")
        return httpx.Response(200, json={"status": "ok", "service": f"{host}-service", "checks": {"database": "ok"}})
    if request.url.path == "/internal/v1/outbox/stats":
        if request.headers.get("x-internal-token") != INTERNAL_TOKEN:
            return httpx.Response(403, json={})
        if host == "ledger":
            return httpx.ReadTimeout("slow")
        if host == "reporting":
            return httpx.Response(500, json={})
        if host == "fraud":
            return httpx.Response(200, text="not json")
        return httpx.Response(
            200,
            json={
                "service": f"{host}-service",
                "pending": 2,
                "failed": 1,
                "published": 10,
                "oldest_pending_age_seconds": 3.5,
            },
        )
    return httpx.Response(404)


@requires_redis
async def test_health_aggregation_with_failing_upstreams(make_settings) -> None:
    rec = Recorder(platform)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/api/v1/system/health", headers=auth("OPERATOR"))
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "degraded"
    services = {s["name"]: s for s in data["services"]}
    assert set(services) == {
        "identity",
        "account",
        "payment",
        "orchestrator",
        "ledger",
        "fraud",
        "notification",
        "reporting",
    }
    assert services["payment"]["status"] == "ok"
    assert services["payment"]["checks"] == {"database": "ok"}
    assert services["payment"]["url"] == "http://payment.test"
    assert services["payment"]["circuit"] == "CLOSED"
    assert isinstance(services["payment"]["latency_ms"], float)
    assert services["ledger"]["status"] == "down" and "ConnectError" in services["ledger"]["error"]
    assert services["fraud"]["status"] == "degraded"
    assert services["fraud"]["checks"]["database"].startswith("error")
    assert services["notification"]["status"] == "down" and services["notification"]["error"] == "HTTP 500"
    assert data["infrastructure"]["redis"] == "ok"
    assert data["infrastructure"]["kafka"] in {"ok", "error"}
    assert "generated_at" in data


async def test_health_reports_infrastructure_errors(make_settings) -> None:
    rec = Recorder(lambda req, body: httpx.Response(200, json={"status": "ok", "checks": {}}))
    settings = make_settings(
        redis_url="redis://127.0.0.1:1/0", kafka_bootstrap_servers="127.0.0.1:1,bad-entry", health_timeout_seconds=0.3
    )
    async with running_gateway(settings, rec.transport()) as (_, client):
        resp = await client.get("/api/v1/system/health", headers=auth("ADMIN"))
    data = resp.json()
    assert data["status"] == "degraded"
    assert all(s["status"] == "ok" for s in data["services"])
    assert data["infrastructure"] == {"redis": "error", "kafka": "error"}
    assert len(data["infrastructure_details"]["kafka"]["errors"]) == 2


async def test_health_kafka_ok_with_listening_broker(make_settings) -> None:
    import asyncio

    server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    rec = Recorder(lambda req, body: httpx.Response(200, json={"status": "ok", "checks": {}}))
    try:
        settings = make_settings(kafka_bootstrap_servers=f"127.0.0.1:{port}")
        async with running_gateway(settings, rec.transport()) as (_, client):
            data = (await client.get("/api/v1/system/health", headers=auth("AUDITOR"))).json()
    finally:
        server.close()
    assert data["infrastructure"]["kafka"] == "ok"


@pytest.mark.parametrize("role", ["CUSTOMER", "FRAUD_ANALYST"])
async def test_system_endpoints_forbidden_for_role(make_settings, role: str) -> None:
    rec = Recorder(platform)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        health = await client.get("/api/v1/system/health", headers=auth(role))
        outbox = await client.get("/api/v1/system/outbox", headers=auth(role))
    assert health.status_code == 403 and outbox.status_code == 403
    assert health.json()["error"]["code"] == "PERMISSION_DENIED"
    assert not rec.requests


async def test_outbox_aggregation_tolerates_failures(make_settings) -> None:
    rec = Recorder(platform)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/api/v1/system/outbox", headers=auth("AUDITOR"))
    assert resp.status_code == 200
    items = {i["service"]: i for i in resp.json()["items"]}
    assert items["payment"] == {
        "service": "payment",
        "pending": 2,
        "failed": 1,
        "published": 10,
        "oldest_pending_age_seconds": 3.5,
        "status": "ok",
        "error": None,
        "producer": "payment-service",
    }
    assert items["ledger"]["status"] == "error" and "ReadTimeout" in items["ledger"]["error"]
    assert items["reporting"]["error"] == "HTTP 500"
    assert items["fraud"]["status"] == "error"
    assert resp.json()["total_pending"] == 2 * 5  # identity, account, payment, orchestrator, notification
    assert all(r.headers["x-internal-token"] == INTERNAL_TOKEN for r, _ in rec.requests)


async def test_system_info(make_settings) -> None:
    async with running_gateway(make_settings(chaos_enabled=False, app_version="9.9.9")) as (_, client):
        resp = await client.get("/api/v1/system/info")
    assert resp.json() == {
        "name": "FinFlow",
        "version": "9.9.9",
        "environment": "test",
        "educational_simulation": True,
        "chaos_enabled": False,
    }


async def test_readiness_probe(make_settings) -> None:
    async with running_gateway(make_settings()) as (_, client):
        resp = await client.get("/health/ready")
    assert resp.status_code == 200
    assert resp.json()["checks"] == {"http_client": "ok"}
