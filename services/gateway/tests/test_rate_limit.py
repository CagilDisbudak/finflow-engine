"""Sliding-window rate limiting against the real Redis (isolated key prefix). / Gerçek Redis ile hız sınırlama."""

from __future__ import annotations

import asyncio
import uuid

import redis.asyncio as aioredis

from gateway_service.ratelimit import RateLimiter
from tests.conftest import REDIS_URL, Recorder, auth, requires_redis, running_gateway

pytestmark = [requires_redis]


async def test_default_limit_per_principal(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(rate_limit_enabled=True, rate_limit_default_per_min=3)
    alice, bob = str(uuid.uuid4()), str(uuid.uuid4())
    async with running_gateway(settings, rec.transport()) as (_, client):
        statuses = [(await client.get("/api/v1/accounts", headers=auth(user_id=alice))) for _ in range(4)]
        other = await client.get("/api/v1/accounts", headers=auth(user_id=bob))
    assert [r.status_code for r in statuses] == [200, 200, 200, 429]
    assert [r.headers["x-ratelimit-remaining"] for r in statuses] == ["2", "1", "0", "0"]
    limited = statuses[-1]
    assert limited.headers["x-ratelimit-limit"] == "3"
    assert 1 <= int(limited.headers["retry-after"]) <= 60
    assert limited.headers["x-ratelimit-reset"] == limited.headers["retry-after"]
    body = limited.json()["error"]
    assert body["code"] == "RATE_LIMITED"
    assert body["details"]["policy"] == "default"
    assert body["correlation_id"] == limited.headers["x-correlation-id"]
    assert other.status_code == 200  # separate bucket per principal / kullanıcı başına ayrı kova
    assert len(rec.requests) == 4


async def test_auth_routes_limited_per_ip(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(rate_limit_enabled=True, rate_limit_auth_per_min=2, rate_limit_default_per_min=100)
    async with running_gateway(settings, rec.transport(), client_ip="10.9.9.9") as (_, client):
        results = [(await client.post("/api/v1/auth/login", json={})).status_code for _ in range(3)]
        register = await client.post("/api/v1/auth/register/", json={})
        me = await client.get("/api/v1/auth/me", headers=auth())
    async with running_gateway(settings, rec.transport(), client_ip="10.9.9.10") as (_, client):
        other_ip = await client.post("/api/v1/auth/login", json={})
    assert results == [200, 200, 429]
    assert register.status_code == 429  # same per-IP auth bucket (trailing slash normalised)
    assert me.status_code == 200  # authenticated identity route uses the default policy
    assert other_ip.status_code == 200


async def test_forwarded_for_trusted_only_when_enabled(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(rate_limit_enabled=True, rate_limit_auth_per_min=1, rate_limit_trust_forwarded_for=True)
    async with running_gateway(settings, rec.transport()) as (_, client):
        first = await client.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "1.1.1.1"})
        second = await client.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "2.2.2.2, 9.9.9.9"})
        again = await client.post("/api/v1/auth/login", json={}, headers={"X-Forwarded-For": "1.1.1.1"})
    assert [first.status_code, second.status_code, again.status_code] == [200, 200, 429]


async def test_payment_write_policy(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(rate_limit_enabled=True, rate_limit_payment_write_per_min=2, rate_limit_default_per_min=50)
    user = str(uuid.uuid4())
    headers = {**auth(user_id=user), "Idempotency-Key": "k-123456789"}
    async with running_gateway(settings, rec.transport()) as (_, client):
        writes = [
            (await client.post("/api/v1/payments/transfers", json={}, headers=headers)).status_code for _ in range(3)
        ]
        read = await client.get("/api/v1/payments", headers=headers)
    assert writes == [200, 200, 429]
    assert read.status_code == 200
    assert read.headers["x-ratelimit-limit"] == "50"


async def test_disabled_rate_limit(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(rate_limit_enabled=False, rate_limit_default_per_min=1)
    async with running_gateway(settings, rec.transport()) as (_, client):
        results = [(await client.get("/api/v1/accounts", headers=auth())) for _ in range(3)]
    assert [r.status_code for r in results] == [200, 200, 200]
    assert "x-ratelimit-limit" not in results[0].headers


async def test_fail_open_when_redis_down(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(
        rate_limit_enabled=True,
        rate_limit_default_per_min=1,
        redis_url="redis://127.0.0.1:1/0",
        rate_limit_redis_timeout=0.2,
    )
    async with running_gateway(settings, rec.transport()) as (app, client):
        results = [(await client.get("/api/v1/accounts", headers=auth())).status_code for _ in range(5)]
        breaker_state = str(app.state.runtime.rate_limiter._breaker.state)
    assert results == [200] * 5
    assert breaker_state == "OPEN"  # Redis skipped after repeated failures / tekrarlı hatalardan sonra atlanır


async def test_sliding_window_frees_slots(make_settings) -> None:
    settings = make_settings(rate_limit_window_seconds=0.5, rate_limit_default_per_min=2)
    client = aioredis.Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        limiter = RateLimiter(client, settings)
        policy = limiter.policies["default"]
        identity = f"user:{uuid.uuid4()}"
        first = [await limiter.hit(policy, identity) for _ in range(3)]
        assert [r.allowed for r in first] == [True, True, False]
        assert first[0].headers()[0] == ("X-RateLimit-Limit", "2")
        await asyncio.sleep(0.6)
        later = await limiter.hit(policy, identity)
        assert later.allowed and later.remaining == 1
    finally:
        await client.aclose()


async def test_concurrent_hits_are_atomic(make_settings) -> None:
    settings = make_settings(rate_limit_default_per_min=10)
    client = aioredis.Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        limiter = RateLimiter(client, settings)
        identity = f"user:{uuid.uuid4()}"
        results = await asyncio.gather(*(limiter.hit(limiter.policies["default"], identity) for _ in range(25)))
        assert sum(r.allowed for r in results) == 10
    finally:
        await client.aclose()


def test_policy_selection(make_settings) -> None:
    class Dummy:
        def register_script(self, _: str) -> None:
            return None

    limiter = RateLimiter(Dummy(), make_settings())
    assert limiter.select("POST", "/api/v1/auth/login", None, "1.2.3.4")[0].name == "auth"
    assert limiter.select("POST", "/api/v1/auth/login", "u1", "1.2.3.4")[1] == "ip:1.2.3.4"
    assert limiter.select("POST", "/api/v1/payments/transfers", "u1", "ip")[0].name == "payment_write"
    assert limiter.select("GET", "/api/v1/payments/x", "u1", "ip") == (limiter.policies["default"], "user:u1")
    assert limiter.select("GET", "/api/v1/system/info", None, "5.5.5.5")[1] == "ip:5.5.5.5"
