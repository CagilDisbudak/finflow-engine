"""Routing table and path classification. / Yönlendirme tablosu ve yol sınıflandırması."""

from __future__ import annotations

import pytest

from gateway_service import routing


@pytest.mark.parametrize(
    ("path", "upstream"),
    [
        ("/api/v1/auth/login", "identity"),
        ("/api/v1/users/1", "identity"),
        ("/api/v1/audit/logs", "identity"),
        ("/api/v1/admin/settings/maintenance_banner", "identity"),
        ("/api/v1/accounts", "account"),
        ("/api/v1/accounts/1/balance", "account"),
        ("/api/v1/payments/transfers", "payment"),
        ("/api/v1/sagas/stats", "orchestrator"),
        ("/api/v1/ledger/trial-balance", "ledger"),
        ("/api/v1/fraud/alerts", "fraud"),
        ("/api/v1/notifications/unread-count", "notification"),
        ("/api/v1/reports/statements", "reporting"),
        ("/api/v1/reconciliation/run", "reporting"),
        ("/api/v1/events/topics", "reporting"),
        ("/api/v1/dashboard/metrics", "reporting"),
        ("/api/v1/system/health", routing.GATEWAY),
        ("/api/v1/admin/simulations/faults", routing.GATEWAY),
        ("/api/v1/docs", routing.GATEWAY),
        ("/.well-known/jwks.json", "identity"),
        ("/api/v1/accountsX", None),
        ("/api/v1/admin/other", None),
        ("/api/v1", None),
        ("/internal/v1/outbox/stats", None),
    ],
)
def test_resolve(path: str, upstream: str | None) -> None:
    assert routing.resolve(path) == upstream


def test_classification() -> None:
    assert routing.is_internal("/internal/v1/outbox/stats")
    assert routing.is_internal("/internal")
    assert routing.is_internal("/api/v1/payments/internal/v1/x")
    assert not routing.is_internal("/api/v1/internalish")
    assert routing.has_dot_segments("/api/v1/payments/../../internal")
    assert routing.has_dot_segments("/api/v1/./payments")
    assert not routing.has_dot_segments("/api/v1/payments/a..b")
    for public in (
        "/api/v1/auth/login",
        "/api/v1/auth/register/",
        "/api/v1/auth/refresh",
        "/api/v1/system/info",
        "/api/v1/docs",
        "/api/v1/docs/payment",
        "/openapi.json",
        "/health/live",
        "/metrics",
        "/.well-known/jwks.json",
    ):
        assert routing.is_public(public), public
    for private in ("/api/v1/auth/me", "/api/v1/auth/logout", "/api/v1/system/health", "/api/v1/payments"):
        assert not routing.is_public(private), private
    assert routing.is_auth_public("/api/v1/auth/login/")
    assert not routing.is_auth_public("/api/v1/auth/me")
    assert routing.normalize("/") == "/"
    assert routing.is_api("/api/v1") and routing.is_api("/api/v1/x") and not routing.is_api("/api/v10")
