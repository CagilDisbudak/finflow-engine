"""Shared fixtures: settings, tokens, in-process gateway, Redis isolation. / Ortak test fikstürleri.

Redis: the shared dev Redis (``localhost:16379``) DB 15 is used with a unique key prefix per test; chaos keys
(``chaos:*``) cannot be prefixed, so tests only assert on the keys they create and clean them up.
Redis: paylaşılan geliştirme Redis'inin 15 numaralı veritabanı, her test için benzersiz önekle kullanılır.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import redis
from fastapi import FastAPI
from finflow_common.auth.testing import generate_test_keypair, make_token

from gateway_service.config import UPSTREAM_NAMES, GatewaySettings
from gateway_service.main import create_app

REDIS_URL = os.getenv("GATEWAY_TEST_REDIS_URL", "redis://localhost:16379/15")
INTERNAL_TOKEN = "test-internal-token"
PRIVATE_KEY, PUBLIC_KEY = generate_test_keypair()


def _redis_ok() -> bool:
    try:
        return bool(redis.Redis.from_url(REDIS_URL, socket_timeout=0.5, socket_connect_timeout=0.5).ping())
    except Exception:  # noqa: BLE001
        return False


REDIS_AVAILABLE = _redis_ok()
requires_redis = pytest.mark.skipif(not REDIS_AVAILABLE, reason="Redis on localhost:16379 not available")


def token(role: str = "CUSTOMER", user_id: str | None = None, **kwargs: Any) -> str:
    return make_token(user_id or str(uuid.uuid4()), role, private_key=PRIVATE_KEY, **kwargs)


def auth(role: str = "CUSTOMER", user_id: str | None = None, **kwargs: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {token(role, user_id, **kwargs)}"}


class FreshAuth(Mapping[str, str]):
    """Headers that mint a new token on every request.

    A module-level ``auth(...)`` token is created once at import; when the laptop sleeps during a long ``make test``
    the wall clock keeps running (pytest's monotonic timer does not), so later tests failed with TOKEN_EXPIRED.
    Her istekte yeni token üreten başlıklar (uyku sonrası süresi dolmuş token sorununu giderir).
    """

    def __init__(self, role: str, user_id: str | None = None) -> None:
        self.role = role
        self.user_id = user_id or str(uuid.uuid4())

    def __getitem__(self, key: str) -> str:
        if key != "Authorization":
            raise KeyError(key)
        return f"Bearer {token(self.role, self.user_id)}"

    def __iter__(self) -> Iterator[str]:
        return iter(("Authorization",))

    def __len__(self) -> int:
        return 1


@pytest.fixture
def sync_redis() -> Any:
    client = redis.Redis.from_url(REDIS_URL, decode_responses=True)
    yield client
    client.close()


@pytest.fixture
def key_prefix(sync_redis: Any) -> Any:
    prefix = f"gwtest-{uuid.uuid4().hex[:12]}"
    yield prefix
    if REDIS_AVAILABLE:
        keys = list(sync_redis.scan_iter(f"{prefix}:*"))
        if keys:
            sync_redis.delete(*keys)


@pytest.fixture
def make_settings(key_prefix: str) -> Callable[..., GatewaySettings]:
    def _make(**overrides: Any) -> GatewaySettings:
        values: dict[str, Any] = {
            "jwt_public_key": PUBLIC_KEY,
            "redis_url": REDIS_URL,
            "chaos_redis_url": REDIS_URL,
            "redis_key_prefix": key_prefix,
            "kafka_bootstrap_servers": "localhost:19094",
            "internal_api_token": INTERNAL_TOKEN,
            "rate_limit_enabled": False,
            "chaos_enabled": True,
            "environment": "test",
            "gateway_self_url": "http://gateway.test",
            "simulation_fault_propagation_seconds": 0.0,
            "health_timeout_seconds": 1.0,
            **{f"{name}_service_url": f"http://{name}.test" for name in UPSTREAM_NAMES},
        }
        values.update(overrides)
        return GatewaySettings(**values)

    return _make


@asynccontextmanager
async def running_gateway(
    settings: GatewaySettings,
    upstream: httpx.AsyncBaseTransport | None = None,
    *,
    self_calls: bool = False,
    client_ip: str = "127.0.0.1",
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """Start the gateway in-process (lifespan included) and return an HTTP client for it."""
    factory = (lambda a: httpx.ASGITransport(app=a)) if self_calls else None
    app = create_app(settings, upstream_transport=upstream, self_transport_factory=factory)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=(client_ip, 5555))
        async with httpx.AsyncClient(transport=transport, base_url="http://gateway.test") as client:
            yield app, client


class Recorder:
    """Fake upstream for ``httpx.MockTransport`` that records requests. / İstekleri kaydeden sahte arka uç."""

    def __init__(self, responder: Callable[[httpx.Request, bytes], Any] | None = None) -> None:
        self.requests: list[tuple[httpx.Request, bytes]] = []
        self.responder = responder

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        self.requests.append((request, body))
        if self.responder is not None:
            result = self.responder(request, body)
            if isinstance(result, Exception):
                raise result
            return result
        return httpx.Response(200, json={"ok": True, "path": request.url.path})

    @property
    def last(self) -> httpx.Request:
        return self.requests[-1][0]

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)
