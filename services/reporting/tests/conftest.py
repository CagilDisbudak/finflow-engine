"""Shared fixtures (real PostgreSQL ``test_reporting``). / Ortak test fikstürleri (gerçek PostgreSQL)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from finflow_common.auth.testing import make_token
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture(autouse=True)
def _no_external_calls(monkeypatch):
    """Dashboard must never reach real Kafka / orchestrator in unit tests. / Dış çağrı yok."""

    def no_lag():
        raise ConnectionError("kafka disabled in tests")

    class DownClient:
        def get(self, *a, **k):
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "orchestrator disabled in tests")

    monkeypatch.setattr("reports.services.fetch_consumer_lag", no_lag)
    monkeypatch.setattr("reports.services.orchestrator_stats_client", lambda: DownClient())


class AuthClient(APIClient):
    user_id: uuid.UUID
    role: Role


@pytest.fixture
def client_for() -> Callable[..., AuthClient]:
    def make(role: Role | str = Role.ADMIN, user_id: uuid.UUID | None = None) -> AuthClient:
        client = AuthClient()
        uid = user_id or uuid.uuid4()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uid, role)}")
        client.user_id = uid
        client.role = Role(role)
        return client

    return make


@pytest.fixture
def admin(client_for) -> AuthClient:
    return client_for(Role.ADMIN)


@pytest.fixture
def anon() -> APIClient:
    return APIClient()


class FakeClient:
    """Fake ``InternalClient``: routes by path; values may be data, callables or exceptions.

    Sahte iç istemci: yola göre yanıt verir; değer veri, çağrılabilir veya istisna olabilir.
    """

    def __init__(self, routes: dict[str, Any] | None = None, *, down: bool = False) -> None:
        self.routes = routes or {}
        self.down = down
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def _resolve(self, method: str, path: str, payload: dict[str, Any]) -> Any:
        self.calls.append((method, path, payload))
        if self.down:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, f"{path} unavailable: connection refused")
        if path not in self.routes:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, f"no fake route for {path}")
        value = self.routes[path]
        if isinstance(value, BaseException):
            raise value
        return value(payload) if callable(value) else value

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self._resolve("GET", path, dict(params or {}))

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        return self._resolve(method, path, dict(kwargs.get("json") or kwargs.get("params") or {}))
