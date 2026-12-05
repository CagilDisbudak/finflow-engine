"""Unit tests for the scenario client and context helpers. / Senaryo istemcisi ve bağlam yardımcıları birim testleri."""

from __future__ import annotations

import asyncio
import re
from decimal import Decimal
from typing import Any

import httpx
import pytest

from gateway_service.simulations.client import ClientTimeout, SimulationClient, TransportFailure
from gateway_service.simulations.context import (
    ScenarioContext,
    ScenarioError,
    Timing,
    generate_password,
    history_complete,
    money,
    new_key,
    plain,
)


def client_for(handler: Any, **kwargs: Any) -> SimulationClient:
    return SimulationClient(
        "http://gw.test/", correlation_id="run-1234567890", transport=httpx.MockTransport(handler), **kwargs
    )


async def test_client_retries_on_429_and_sends_headers() -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"code": "RATE_LIMITED"}})
        if len(calls) == 2:
            return httpx.Response(429, headers={"Retry-After": "soon"}, json={})
        return httpx.Response(202, json={"id": "p"}, headers={"Idempotent-Replayed": "TRUE"})

    client = client_for(handler, max_retry_wait=0.01)
    result = await client.request(
        "POST", "/api/v1/payments/transfers", token="t", json={"a": 1}, idempotency_key="key-123456"
    )
    await client.aclose()
    assert result.status == 202 and result.ok and result.replayed
    assert len(calls) == 3
    sent = calls[0]
    assert sent.headers["authorization"] == "Bearer t"
    assert sent.headers["idempotency-key"] == "key-123456"
    assert sent.headers["x-correlation-id"] == "run-1234567890"


async def test_client_gives_up_after_rate_limit_retries() -> None:
    client = client_for(
        lambda r: httpx.Response(429, headers={"Retry-After": "0"}, text="slow down"), rate_limit_retries=1
    )
    result = await client.request("GET", "/x")
    await client.aclose()
    assert result.status == 429 and result.body == "slow down"
    assert result.error_code is None and result.describe() == "HTTP 429"


async def test_client_transport_failure_and_timeout() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return httpx.Response(200)

    with pytest.raises(TransportFailure):
        await client_for(refuse).request("GET", "/x")
    with pytest.raises(ClientTimeout):
        await client_for(slow).request("GET", "/x", timeout=0.05)


def test_helpers() -> None:
    good = {
        "status_history": [
            {"from_status": None, "to_status": "CREATED"},
            {"from_status": "CREATED", "to_status": "VALIDATING"},
            {"from_status": "VALIDATING", "to_status": "COMPLETED"},
        ]
    }
    assert history_complete(good, ["CREATED", "COMPLETED"]) == (True, ["CREATED", "VALIDATING", "COMPLETED"])
    assert history_complete(good, ["COMPLETED", "CREATED"])[0] is False
    assert history_complete({"status_history": []}, ["CREATED"]) == (False, [])
    broken = {
        "status_history": [
            {"from_status": None, "to_status": "CREATED"},
            {"from_status": "PROCESSING", "to_status": "COMPLETED"},
        ]
    }
    assert history_complete(broken, ["CREATED"])[0] is False
    assert money("x").is_nan() and money("1.5") == Decimal("1.5")
    assert plain({"a": Decimal("1"), "b": (Decimal("NaN"),), "c": {1: "x"}}) == {
        "a": "1.00",
        "b": ["NaN"],
        "c": {"1": "x"},
    }
    password = generate_password()
    assert len(password) >= 10 and re.search(r"[A-Z]", password) and re.search(r"[a-z]", password)
    assert re.search(r"\d", password) and re.search(r"[^A-Za-z0-9]", password)
    key = new_key("x")
    assert 8 <= len(key) <= 128 and re.fullmatch(r"[A-Za-z0-9_\-:.]+", key)
    timing = Timing(scale=0.001)
    assert timing.millis(100) == 1 and timing.seconds(10) == pytest.approx(0.01)


class FailingFaults:
    def __init__(self, fail: bool) -> None:
        self.fail = fail
        self.cleared: list[tuple[str, str]] = []

    async def clear(self, service: str, fault: str) -> int:
        if self.fail:
            raise RuntimeError("redis down")
        self.cleared.append((service, fault))
        return 1


def make_ctx(handler: Any, faults: Any = None, **timing: Any) -> ScenarioContext:
    async def persist() -> None:
        return None

    return ScenarioContext(
        run={"run_id": "r", "steps": []},
        client=client_for(handler),
        admin_token="adm",
        timing=Timing(
            **{"poll_interval": 0.01, "payment_timeout": 0.1, "health_timeout": 0.05, "fault_propagation": 0, **timing}
        ),
        email_domain="finflow.local",
        persist=persist,
        fallback_faults=faults or FailingFaults(False),
    )


async def test_clear_faults_falls_back_to_redis_and_reports_failures() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE":
            if request.url.params["service"] == "ledger":
                raise httpx.ConnectError("self call refused")
            return httpx.Response(500)
        return httpx.Response(201, json={})

    fallback = FailingFaults(False)
    ctx = make_ctx(handler, fallback)
    await ctx.inject("ledger", "unavailable")
    await ctx.inject("payment", "delay_ms", 10)
    await ctx.clear_faults()
    assert fallback.cleared == [("ledger", "unavailable"), ("payment", "delay_ms")]
    assert ctx.run["steps"][-1]["status"] == "SUCCESS"

    broken = make_ctx(handler, FailingFaults(True))
    await broken.inject("payment", "delay_ms", 10)
    await broken.clear_faults()
    assert broken.run["steps"][-1]["status"] == "ERROR"
    await broken.clear_faults()  # nothing left → no-op


@pytest.mark.parametrize(
    ("handler", "action", "message"),
    [
        (lambda r: httpx.Response(201, json={"user": {}}), "register", "did not contain"),
        (lambda r: httpx.Response(201, json={}), "open", "has no id"),
        (lambda r: httpx.Response(400, json={"error": {"code": "VALIDATION_ERROR"}}), "fund", "rejected"),
        (
            lambda r: (
                httpx.Response(202, json={"id": "p"})
                if r.method == "POST"
                else httpx.Response(200, json={"id": "p", "status": "FAILED", "failure_code": "X"})
            ),
            "fund",
            "ended FAILED",
        ),
        (
            lambda r: httpx.Response(200, json={"available_balance": "5.00", "reserved_balance": "0"}),
            "require",
            "Precondition failed",
        ),
        (lambda r: httpx.Response(500, json={}), "checked", "rejected"),
        (lambda r: httpx.Response(409, json={"error": {"code": "IDEMPOTENCY_KEY_REUSED"}}), "retry", "failed"),
        (lambda r: httpx.Response(400, json={}), "get", "Reading payment"),
        (
            lambda r: httpx.Response(200, json={"services": [{"name": "payment", "status": "down"}]}),
            "ready",
            "Timed out",
        ),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("x")), "trial", "failed"),
    ],
)
async def test_context_error_paths(handler: Any, action: str, message: str) -> None:
    ctx = make_ctx(handler)
    customer = type("C", (), {"label": "A", "token": "t", "user_id": "u"})()
    actions = {
        "register": lambda: ctx.register_customer("A"),
        "open": lambda: ctx.open_account(customer, "n"),
        "fund": lambda: ctx.fund(customer, "acc", "1.00"),
        "require": lambda: ctx.require_balance(customer, "acc", "10.00"),
        "checked": lambda: ctx.create_payment_checked("transfers", customer, {}, "key-12345678"),
        "retry": lambda: ctx.retry_same_key("transfers", customer, {}, "key-12345678"),
        "get": lambda: ctx.get_payment(customer, "p"),
        "ready": lambda: ctx.wait_service_ready("payment"),
        "trial": lambda: ctx.trial_balance(),
    }
    with pytest.raises(ScenarioError, match=message):
        await actions[action]()


async def test_retry_same_key_handles_transient_errors_and_saga_lookup() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/v1/sagas"):
            raise httpx.ConnectError("down")
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ConnectError("restarting")
        if calls["n"] == 2:
            return httpx.Response(409, json={"error": {"code": "CONFLICT"}})
        return httpx.Response(200, json={"id": "p"}, headers={"Idempotent-Replayed": "true"})

    ctx = make_ctx(handler, payment_timeout=5)
    customer = type("C", (), {"label": "A", "token": "t", "user_id": "u"})()
    result = await ctx.retry_same_key("transfers", customer, {}, "key-12345678")
    assert result.replayed and calls["n"] == 3
    assert await ctx.saga("p") == []
    assert ctx.verification()["passed"] is False  # no checks recorded → not passed
