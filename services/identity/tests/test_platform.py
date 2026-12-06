"""Platform endpoints and cross-cutting behaviour (JWKS, probes, metrics, OpenAPI, CORS, chaos, internal).

Platform uç noktaları ve kesişen davranışlar.
"""

from __future__ import annotations

import pytest
from django.test import RequestFactory
from finflow_common.chaos import Chaos

from identity_service import chaos as chaos_module
from identity_service.request_meta import client_ip
from identity_service.throttling import AuthScopedRateThrottle
from tests.helpers import FakeRedis
from users.keys import get_key_material


@pytest.mark.django_db
def test_jwks_document(api_client):
    response = api_client.get("/.well-known/jwks.json", HTTP_AUTHORIZATION="Bearer garbage")  # public anyway
    assert response.status_code == 200
    assert response["Cache-Control"] == "public, max-age=300"
    [key] = response.json()["keys"]
    assert set(key) == {"kty", "n", "e", "kid", "alg", "use"}
    assert (key["kty"], key["alg"], key["use"]) == ("RSA", "RS256", "sig")
    assert key["kid"] == get_key_material().kid
    assert "d" not in key  # no private exponent / özel üs yok


@pytest.mark.django_db
def test_health_and_metrics(api_client):
    live = api_client.get("/health/live")
    assert live.status_code == 200
    assert live.json()["service"] == "identity-service"
    ready = api_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": "ok", "redis": "ok", "signing_key": "ok"}
    metrics = api_client.get("/metrics")
    assert metrics.status_code == 200
    assert b"finflow_http_requests_total" in metrics.content


@pytest.mark.django_db
def test_readiness_reports_degraded_dependencies(api_client, settings, monkeypatch):
    from identity_service import views

    def broken() -> None:
        raise ConnectionError("down")

    monkeypatch.setattr(views, "_redis_check", broken)
    ready_view = views.make_ready_view({"redis": broken})
    response = ready_view(RequestFactory().get("/health/ready"))
    assert response.status_code == 503


@pytest.mark.django_db
def test_readiness_checks_redis_cache_when_configured(settings):
    from identity_service import views

    settings.REDIS_URL = "redis://configured-in-test:6379/1"
    views._redis_check()  # LocMem cache in tests stands in for Redis


@pytest.mark.django_db
def test_openapi_schema_and_docs(api_client):
    response = api_client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    paths = schema["paths"]
    for path in ("/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout",
                 "/api/v1/auth/me", "/api/v1/users", "/api/v1/users/{user_id}", "/api/v1/audit/logs",
                 "/api/v1/admin/settings", "/api/v1/admin/settings/{key}"):
        assert path in paths, path
    assert "/internal/v1/outbox/stats" not in paths
    assert schema["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    assert api_client.get("/docs").status_code == 200


@pytest.mark.django_db
def test_correlation_id_cors_and_security_headers(api_client):
    response = api_client.get("/health/live", HTTP_X_CORRELATION_ID="corr-test-123456",
                              HTTP_ORIGIN="http://localhost:5173")
    assert response["X-Correlation-ID"] == "corr-test-123456"
    assert response["Access-Control-Allow-Origin"] == "http://localhost:5173"
    assert response["X-Content-Type-Options"] == "nosniff"
    preflight = api_client.options("/api/v1/auth/login", HTTP_ORIGIN="http://localhost:5173",
                                   HTTP_ACCESS_CONTROL_REQUEST_METHOD="POST",
                                   HTTP_ACCESS_CONTROL_REQUEST_HEADERS="authorization,content-type,x-correlation-id")
    assert preflight.status_code == 200
    assert "x-correlation-id" in preflight["Access-Control-Allow-Headers"]
    other = api_client.get("/health/live", HTTP_ORIGIN="http://evil.example")
    assert "Access-Control-Allow-Origin" not in other


@pytest.mark.django_db
def test_unknown_route_returns_standard_json_error(api_client, settings):
    settings.DEBUG = False
    response = api_client.get("/nope")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


def test_server_error_handler_returns_standard_body():
    from identity_service.views import server_error

    response = server_error(RequestFactory().get("/boom"))
    assert response.status_code == 500
    assert b"INTERNAL_ERROR" in response.content


@pytest.mark.django_db
def test_internal_outbox_stats_requires_internal_token(api_client):
    assert api_client.get("/internal/v1/outbox/stats").status_code == 403
    assert api_client.get("/internal/v1/outbox/stats", HTTP_X_INTERNAL_TOKEN="wrong").status_code == 403
    response = api_client.get("/internal/v1/outbox/stats", HTTP_X_INTERNAL_TOKEN="test-internal-token")
    assert response.status_code == 200
    assert set(response.json()) == {"service", "pending", "failed", "published", "discarded",
                                   "oldest_pending_age_seconds"}
    assert response.json()["service"] == "identity-service"


@pytest.mark.django_db
def test_chaos_unavailable_returns_503_but_keeps_probes_and_jwks(api_client, monkeypatch):
    fake = Chaos("identity", client=FakeRedis({"chaos:identity:unavailable": "1", "chaos:identity:delay_ms": "1"}))
    monkeypatch.setattr(chaos_module, "get_api_chaos", lambda: fake)
    response = api_client.post("/api/v1/auth/login", {"email": "a@b.test", "password": "x"}, format="json")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert api_client.get("/health/live").status_code == 200
    assert api_client.get("/.well-known/jwks.json").status_code == 200


def test_chaos_is_disabled_by_default():
    chaos_module.get_api_chaos.cache_clear()
    assert chaos_module.get_api_chaos().enabled is False


@pytest.mark.django_db
def test_throttle_fails_open_when_cache_is_down(monkeypatch):
    from rest_framework.throttling import ScopedRateThrottle

    def explode(*args, **kwargs):
        raise ConnectionError("redis down")

    monkeypatch.setattr(ScopedRateThrottle, "allow_request", explode)
    assert AuthScopedRateThrottle().allow_request(RequestFactory().post("/"), view=None) is True


@pytest.mark.parametrize(
    ("remote", "xff", "num_proxies", "expected"),
    [
        ("10.0.0.5", None, 1, "10.0.0.5"),
        ("10.0.0.5", "1.1.1.1, 2.2.2.2", 1, "2.2.2.2"),
        ("10.0.0.5", "1.1.1.1, 2.2.2.2", 2, "1.1.1.1"),
        ("10.0.0.5", "1.1.1.1", 0, "10.0.0.5"),
        ("10.0.0.5", "garbage", 1, None),
        ("10.0.0.5", " , ", 1, "10.0.0.5"),
    ],
)
def test_client_ip(remote, xff, num_proxies, expected, monkeypatch):
    from rest_framework.settings import api_settings

    monkeypatch.setattr(api_settings, "NUM_PROXIES", num_proxies)
    meta = {"REMOTE_ADDR": remote}
    if xff is not None:
        meta["HTTP_X_FORWARDED_FOR"] = xff
    request = RequestFactory().get("/", **meta)
    assert client_ip(request) == expected
