"""Per-upstream circuit breaker. / Arka uç başına devre kesici."""

from __future__ import annotations

import asyncio

import httpx

from tests.conftest import Recorder, auth, running_gateway


async def test_circuit_opens_after_failures_and_recovers(make_settings) -> None:
    state = {"healthy": False}

    def responder(request: httpx.Request, body: bytes) -> httpx.Response:
        if state["healthy"]:
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(503, json={"error": {"code": "SERVICE_UNAVAILABLE", "message": "down"}})

    rec = Recorder(responder)
    settings = make_settings(circuit_failure_threshold=3, circuit_recovery_seconds=0.3)
    async with running_gateway(settings, rec.transport()) as (app, client):
        failures = [(await client.get("/api/v1/ledger/accounts", headers=auth("ADMIN"))) for _ in range(3)]
        assert [r.status_code for r in failures] == [503, 503, 503]
        assert failures[0].json()["error"]["code"] == "SERVICE_UNAVAILABLE"  # upstream body passed through

        blocked = await client.get("/api/v1/ledger/accounts", headers=auth("ADMIN"))
        assert blocked.status_code == 503
        assert blocked.json()["error"]["code"] == "CIRCUIT_OPEN"
        assert blocked.json()["error"]["details"]["upstream"] == "ledger"
        assert len(rec.requests) == 3  # fail fast: upstream not called / hızlı başarısızlık

        other = await client.get("/api/v1/accounts", headers=auth())  # other upstreams unaffected
        assert other.status_code == 503 and other.json()["error"]["code"] == "SERVICE_UNAVAILABLE"

        await asyncio.sleep(0.35)
        state["healthy"] = True
        trial = await client.get("/api/v1/ledger/accounts", headers=auth("ADMIN"))
        assert trial.status_code == 200
        assert str(app.state.runtime.registry.get("ledger").breaker.state) == "CLOSED"


async def test_connection_errors_open_circuit(make_settings) -> None:
    rec = Recorder(lambda req, body: httpx.ConnectError("refused"))
    settings = make_settings(circuit_failure_threshold=2, circuit_recovery_seconds=60)
    async with running_gateway(settings, rec.transport()) as (_, client):
        codes = [
            (await client.get("/api/v1/fraud/alerts", headers=auth("ADMIN"))).json()["error"]["code"] for _ in range(3)
        ]
        health = await client.get("/api/v1/system/health", headers=auth("ADMIN"))
    assert codes == ["SERVICE_UNAVAILABLE", "SERVICE_UNAVAILABLE", "CIRCUIT_OPEN"]
    fraud = next(s for s in health.json()["services"] if s["name"] == "fraud")
    assert fraud["circuit"] == "OPEN"


async def test_client_errors_do_not_trip_circuit(make_settings) -> None:
    rec = Recorder(lambda req, body: httpx.Response(404, json={"error": {"code": "NOT_FOUND"}}))
    settings = make_settings(circuit_failure_threshold=2)
    async with running_gateway(settings, rec.transport()) as (_, client):
        codes = [(await client.get("/api/v1/payments/x", headers=auth())).status_code for _ in range(4)]
    assert codes == [404] * 4
