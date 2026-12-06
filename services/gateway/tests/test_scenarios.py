"""Scenarios executed end-to-end against an in-process fake platform. / Senaryoların sahte platformda uçtan uca testi.

Path: scenario client → gateway (JWT, rate limit, proxy) → FakeBank; faults travel through the gateway's
own simulation API into Redis and are read back by the fake with ``finflow_common.chaos.Chaos``.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from gateway_service.simulations import scenarios as scenario_module
from gateway_service.simulations.context import ScenarioError
from gateway_service.simulations.scenarios import SCENARIOS, Scenario
from tests.conftest import PRIVATE_KEY, PUBLIC_KEY, FreshAuth, requires_redis, running_gateway
from tests.fakebank import FakeBank

pytestmark = [requires_redis]
BASE = "/api/v1/admin/simulations"
ADMIN = FreshAuth("ADMIN")  # fresh token per request (see conftest.FreshAuth)
SIM_SETTINGS: dict[str, Any] = {
    "simulation_time_scale": 0.1,
    "simulation_poll_interval_seconds": 0.02,
    "simulation_payment_timeout_seconds": 10,
    "simulation_health_timeout_seconds": 10,
    "simulation_run_timeout_seconds": 60,
    "simulation_fault_ttl_seconds": 60,
    "rate_limit_enabled": True,
    "rate_limit_default_per_min": 100_000,
    "rate_limit_payment_write_per_min": 1_000,
}


class Env:
    def __init__(self, app: Any, client: httpx.AsyncClient, bank: FakeBank, redis: Any) -> None:
        self.app, self.client, self.bank, self.redis = app, client, bank, redis

    async def start(self, scenario_id: str) -> str:
        resp = await self.client.post(f"{BASE}/{scenario_id}/run", headers=ADMIN)
        assert resp.status_code == 202, resp.text
        assert resp.json()["status"] == "RUNNING"
        return resp.json()["run_id"]

    async def wait(self, run_id: str, timeout: float = 60.0) -> dict[str, Any]:
        async with asyncio.timeout(timeout):
            while True:
                resp = await self.client.get(f"{BASE}/runs/{run_id}", headers=ADMIN)
                assert resp.status_code == 200
                run = resp.json()
                if run["status"] != "RUNNING":
                    return run
                await asyncio.sleep(0.05)

    async def run(self, scenario_id: str) -> dict[str, Any]:
        return await self.wait(await self.start(scenario_id))


@pytest.fixture
async def make_env(make_settings, sync_redis) -> AsyncIterator[Any]:
    banks: list[FakeBank] = []

    def fault_keys() -> list[str]:
        return [f"chaos:{f.replace('.', ':')}" for s in SCENARIOS.values() for f in s.faults]

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def factory(**overrides: Any) -> AsyncIterator[Env]:
        bank = FakeBank(sync_redis, PUBLIC_KEY, PRIVATE_KEY)
        banks.append(bank)
        settings = make_settings(**{**SIM_SETTINGS, **overrides})
        async with running_gateway(settings, httpx.ASGITransport(app=bank), self_calls=True) as (app, client):
            yield Env(app, client, bank, sync_redis)

    yield factory
    for bank in banks:
        for task in list(bank.tasks):
            task.cancel()
    sync_redis.delete(*fault_keys())


def assert_well_formed(run: dict[str, Any]) -> None:
    assert run["started_at"] and run["finished_at"] and isinstance(run["duration_ms"], int)
    assert run["steps"], "no steps logged"
    for step in run["steps"]:
        assert step["at"] and step["message"] and step["message_tr"], step
        assert step["status"] in {"INFO", "SUCCESS", "WARNING", "ERROR"}
    assert "Bearer" not in str(run) and "eyJ" not in str(run)  # tokens are never persisted / token saklanmaz


@pytest.mark.parametrize("scenario_id", sorted(SCENARIOS))
async def test_scenario_passes(make_env, scenario_id: str) -> None:
    async with make_env() as env:
        run = await env.run(scenario_id)
        assert run["status"] == "PASSED", [s["message"] for s in run["steps"] if s["status"] == "ERROR"]
        assert_well_formed(run)
        verification = run["verification"]
        assert verification["passed"] is True and run["error"] is None
        assert verification["checks_total"] == verification["checks_passed"] >= 3
        for check in verification["checks"]:
            assert check["passed"] and check["description"] and check["description_tr"]
        for fault in (*SCENARIOS[scenario_id].faults, "fraud.force_fraud_decision"):  # cleared in finally
            assert not env.redis.exists(f"chaos:{fault.replace('.', ':')}")
        assert any("pinned to APPROVE" in s["message"] for s in run["steps"])
        assert "Bearer" not in str(run)
        assert env.bank.min_available is None or env.bank.min_available >= 0
        listing = (await env.client.get(f"{BASE}/runs", headers=ADMIN)).json()["items"]
        assert listing[0]["run_id"] == run["run_id"] and listing[0]["verification_passed"] is True
        assert "steps" not in listing[0] and listing[0]["step_count"] == len(run["steps"])


async def test_duplicate_request_timeout_details(make_env) -> None:
    async with make_env() as env:
        run = await env.run("duplicate-request-timeout")
    checks = {c["name"]: c for c in run["verification"]["checks"]}
    assert {
        "client_timeout_observed",
        "idempotent_replay",
        "single_payment",
        "payment_completed",
        "balance_a",
        "balance_b",
        "single_ledger_entry",
        "trial_balance",
        "status_history_complete",
    } <= set(checks)
    assert checks["balance_a"]["actual"] == {"available": "800.00", "reserved": "0.00"}
    assert checks["status_history_complete"]["actual"] == [
        "CREATED",
        "VALIDATING",
        "FRAUD_CHECK",
        "FUNDS_RESERVED",
        "PROCESSING",
        "COMPLETED",
    ]
    messages = " ".join(s["message"] for s in run["steps"])
    assert "Client timed out" in messages and "SAME Idempotency-Key" in messages
    assert any("zaman aşımına" in s["message_tr"] for s in run["steps"])
    assert run["verification"]["summary"]["payment_id"]


async def test_scenario_detects_missing_idempotency(make_env) -> None:
    async with make_env(simulation_payment_timeout_seconds=2) as env:
        env.bank.ignore_idempotency = True
        run = await env.run("duplicate-request-timeout")
    assert run["status"] == "FAILED"
    failed = {c["name"] for c in run["verification"]["checks"] if not c["passed"]}
    assert {"idempotent_replay", "single_payment", "balance_a"} <= failed
    assert run["verification"]["passed"] is False


async def test_scenario_times_out_with_clear_message_and_clears_faults(make_env) -> None:
    async with make_env(simulation_payment_timeout_seconds=0.5) as env:
        env.bank.stall = True
        env.bank.reject_first_deposits = 0
        run = await env.run("concurrent-withdrawals")
        assert run["status"] == "FAILED"
        assert run["error"]["message"].startswith("Timed out after 0.5 s waiting for payments")
        assert "son duruma" in run["error"]["message_tr"]

        env.bank.stall = False
        run2_id = await env.start("fraud-rejection")
        await asyncio.sleep(0)
        run2 = await env.wait(run2_id)
        assert run2["status"] == "PASSED"
        assert not env.redis.exists("chaos:fraud:force_fraud_decision")


async def test_run_timeout(make_env) -> None:
    async with make_env(simulation_run_timeout_seconds=0.3) as env:
        env.bank.stall = True
        run = await env.run("ledger-outage")
        assert run["status"] == "FAILED"
        assert run["error"]["message"] == "Scenario timed out after 0.3 s"
        assert not env.redis.exists("chaos:ledger:unavailable")


async def test_only_one_run_at_a_time(make_env) -> None:
    async with make_env(simulation_payment_timeout_seconds=1) as env:
        env.bank.stall = True
        first = await env.start("fraud-rejection")
        second = await env.client.post(f"{BASE}/saga-failure/run", headers=ADMIN)
        assert second.status_code == 409
        assert second.json()["error"]["code"] == "CONFLICT"
        assert second.json()["error"]["details"]["run_id"] == first
        await env.wait(first)
        third = await env.client.post(f"{BASE}/saga-failure/run", headers=ADMIN)
        assert third.status_code == 202  # lock released / kilit bırakıldı
        await env.wait(third.json()["run_id"])


async def test_funding_retries_while_account_propagates(make_env) -> None:
    async with make_env() as env:
        env.bank.reject_first_deposits = 2
        run = await env.run("notification-failure")
    assert run["status"] == "PASSED"
    assert any("not yet known to the payment service" in s["message"] for s in run["steps"])


async def test_unexpected_error_and_scenario_error(make_env, monkeypatch) -> None:
    async def boom(ctx: Any) -> None:
        await ctx.inject("ledger", "unavailable", "1")
        raise RuntimeError("kaboom")

    async def refuse(ctx: Any) -> None:
        raise ScenarioError("Custom failure", "Özel hata", {"why": "test"})

    monkeypatch.setitem(scenario_module.SCENARIOS, "boom", Scenario("boom", "Boom", "Bum", "d", "d", (), boom))
    monkeypatch.setitem(scenario_module.SCENARIOS, "refuse", Scenario("refuse", "R", "R", "d", "d", (), refuse))
    async with make_env() as env:
        crashed = await env.run("boom")
        refused = await env.run("refuse")
        assert not env.redis.exists("chaos:ledger:unavailable")  # cleared by the runner's safety net
    assert crashed["status"] == "FAILED"
    assert crashed["error"]["message"] == "Unexpected error: RuntimeError: kaboom"
    assert refused["error"] == {"message": "Custom failure", "message_tr": "Özel hata"}
    error_step = next(step for step in refused["steps"] if step["message"] == "Custom failure")
    assert error_step["data"] == {"why": "test"} and error_step["status"] == "ERROR"


async def test_shutdown_cancels_running_simulation(make_env, sync_redis) -> None:
    async with make_env(simulation_payment_timeout_seconds=30) as env:
        env.bank.stall_transfers = True
        run_id = await env.start("fraud-rejection")
        async with asyncio.timeout(10):
            while not sync_redis.exists("chaos:fraud:force_fraud_decision"):
                await asyncio.sleep(0.02)
        run_key = env.app.state.runtime.runs.run_key(run_id)
    # Lifespan exited → the runner cancelled the task; the record survives in Redis.
    # Lifespan bitti → çalıştırma iptal edildi; kayıt Redis'te kalır.
    run = json.loads(sync_redis.get(run_key))
    assert run["status"] == "FAILED"
    assert run["error"]["message"] == "Run cancelled (gateway shutting down)"
    assert not sync_redis.exists("chaos:fraud:force_fraud_decision")
