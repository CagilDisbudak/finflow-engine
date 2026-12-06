"""Authorization matrix (ARCHITECTURE §10.3), auth errors and infrastructure endpoints.

Yetkilendirme matrisi, kimlik doğrulama hataları ve altyapı uç noktaları.
"""

from __future__ import annotations

import uuid

import pytest

from finflow_common.auth.testing import make_token
from finflow_common.events.schemas import Role

pytestmark = pytest.mark.django_db

ALL_GET = [
    "/api/v1/dashboard/metrics",
    "/api/v1/dashboard/timeseries",
    "/api/v1/dashboard/kafka-lag",
    "/api/v1/reports/transactions",
    "/api/v1/reports/statements",
    "/api/v1/reports/daily-summary",
    "/api/v1/reports/failed-payments",
    "/api/v1/reports/fraud-alerts",
    "/api/v1/reconciliation/reports",
    "/api/v1/reconciliation/discrepancies",
    "/api/v1/events",
    "/api/v1/events/topics",
]

# endpoint → roles allowed (others get 403) / uç nokta → izinli roller
STAFF_ONLY = {
    "/api/v1/reports/daily-summary": {Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN},
    "/api/v1/reports/failed-payments": {Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN},
    "/api/v1/reports/fraud-alerts": {Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN},
    "/api/v1/reconciliation/reports": {Role.OPERATOR, Role.AUDITOR, Role.ADMIN},
    "/api/v1/reconciliation/discrepancies": {Role.OPERATOR, Role.AUDITOR, Role.ADMIN},
    "/api/v1/events": {Role.OPERATOR, Role.AUDITOR, Role.ADMIN},
    "/api/v1/events/topics": {Role.OPERATOR, Role.AUDITOR, Role.ADMIN},
}


@pytest.mark.parametrize("url", ALL_GET)
def test_unauthenticated_is_401(anon, url):
    resp = anon.get(url)
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert resp["X-Correlation-ID"]


def test_invalid_and_expired_tokens(anon):
    anon.credentials(HTTP_AUTHORIZATION="Bearer not-a-jwt")
    resp = anon.get("/api/v1/dashboard/metrics")
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "TOKEN_INVALID"
    anon.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uuid.uuid4(), Role.ADMIN, ttl=-60)}")
    resp = anon.get("/api/v1/dashboard/metrics")
    assert resp.status_code == 401 and resp.json()["error"]["code"] == "TOKEN_EXPIRED"
    anon.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(uuid.uuid4(), Role.ADMIN, token_type='refresh')}")
    assert anon.get("/api/v1/dashboard/metrics").status_code == 401


@pytest.mark.parametrize(("url", "allowed"), list(STAFF_ONLY.items()))
@pytest.mark.parametrize("role", list(Role))
def test_role_matrix(client_for, url, allowed, role):
    resp = client_for(role).get(url)
    if role in allowed:
        assert resp.status_code == 200, (role, url, resp.content)
    else:
        assert resp.status_code == 403, (role, url)
        assert resp.json()["error"]["code"] == "PERMISSION_DENIED"


def test_customer_endpoints_open_to_customers(client_for):
    c = client_for(Role.CUSTOMER)
    for url in ("/api/v1/dashboard/metrics", "/api/v1/dashboard/timeseries", "/api/v1/reports/transactions"):
        assert c.get(url).status_code == 200


def test_correlation_id_is_echoed(admin):
    resp = admin.get("/api/v1/dashboard/metrics", HTTP_X_CORRELATION_ID="corr-test-12345")
    assert resp["X-Correlation-ID"] == "corr-test-12345"


# --------------------------------------------------------------------------------------------------
# infrastructure endpoints / altyapı uç noktaları
# --------------------------------------------------------------------------------------------------
def test_health_live(anon):
    resp = anon.get("/health/live")
    assert resp.status_code == 200 and resp.json() == {"status": "ok", "service": "reporting-service"}


def test_health_ready_ok_and_degraded(anon, monkeypatch):
    resp = anon.get("/health/ready")
    assert resp.status_code == 200, resp.content  # real PostgreSQL + Redis
    assert resp.json()["checks"] == {"database": "ok", "redis": "ok"}

    def broken():
        raise ConnectionError("down")

    from reporting_service import views

    monkeypatch.setitem(views.ready_view.__closure__[0].cell_contents, "redis", broken)
    resp = anon.get("/health/ready")
    assert resp.status_code == 503 and resp.json()["checks"]["redis"].startswith("error")


def test_metrics_endpoint_includes_reconciliation_gauges(anon):
    resp = anon.get("/metrics")
    assert resp.status_code == 200
    text = resp.content.decode()
    assert "finflow_reconciliation_open_discrepancies" in text
    assert "finflow_http_requests_total" in text


def test_openapi_json_is_public(anon):
    resp = anon.get("/openapi.json")
    assert resp.status_code == 200
    spec = resp.json()
    paths = spec["paths"]
    for p in ("/api/v1/dashboard/metrics", "/api/v1/reports/statements", "/api/v1/reconciliation/run",
              "/api/v1/events/{event_id}", "/api/v1/reconciliation/discrepancies/{discrepancy_id}/review"):
        assert p in paths, p
    assert "/internal/v1/outbox/stats" not in paths
    assert spec["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"


def test_internal_outbox_stats_requires_token(anon):
    assert anon.get("/internal/v1/outbox/stats").status_code == 403
    assert anon.get("/internal/v1/outbox/stats", HTTP_X_INTERNAL_TOKEN="wrong").status_code == 403
    resp = anon.get("/internal/v1/outbox/stats", HTTP_X_INTERNAL_TOKEN="test-internal-token")
    assert resp.status_code == 200
    assert resp.json() == {"service": "reporting-service", "pending": 0, "failed": 0, "published": 0,
                           "discarded": 0, "oldest_pending_age_seconds": 0.0}
