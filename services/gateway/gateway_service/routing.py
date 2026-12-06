"""Routing table (ARCHITECTURE §10.2) and path classification. / Yönlendirme tablosu ve yol sınıflandırması.

* Prefix matching is segment aware: ``/api/v1/accounts`` matches ``/api/v1/accounts/1`` but not
  ``/api/v1/accountsX``. / Önek eşleşmesi segment bazlıdır.
* ``/internal/*`` is never routed (404) and paths with dot segments are rejected, because httpx would
  normalise ``/api/v1/payments/../../internal`` into an internal URL. / ``/internal/*`` asla yönlendirilmez;
  nokta segmentli yollar reddedilir (aksi halde httpx yolu normalleştirip iç uç noktalara ulaşabilirdi).
"""

from __future__ import annotations

GATEWAY = "gateway"
JWKS_PATH = "/.well-known/jwks.json"
API_PREFIX = "/api/v1"

# (prefix, upstream) – longest prefix wins / en uzun önek kazanır
ROUTES: tuple[tuple[str, str], ...] = (
    ("/api/v1/auth", "identity"),
    ("/api/v1/users", "identity"),
    ("/api/v1/audit", "identity"),
    ("/api/v1/admin/settings", "identity"),
    ("/api/v1/accounts", "account"),
    ("/api/v1/payments", "payment"),
    ("/api/v1/sagas", "orchestrator"),
    ("/api/v1/ledger", "ledger"),
    ("/api/v1/fraud", "fraud"),
    ("/api/v1/notifications", "notification"),
    ("/api/v1/reports", "reporting"),
    ("/api/v1/reconciliation", "reporting"),
    ("/api/v1/events", "reporting"),
    ("/api/v1/dashboard", "reporting"),
    ("/api/v1/system", GATEWAY),
    ("/api/v1/admin/simulations", GATEWAY),
    ("/api/v1/docs", GATEWAY),
)
_SORTED_ROUTES = sorted(ROUTES, key=lambda r: len(r[0]), reverse=True)

# Public auth endpoints are also rate limited per client IP. / Herkese açık kimlik uç noktaları IP başına sınırlanır.
AUTH_PUBLIC_PATHS: frozenset[str] = frozenset({
    "/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/auth/refresh",
    # single sign-on (ADR-0012) / tek oturum açma
    "/api/v1/auth/oidc/config", "/api/v1/auth/oidc/start", "/api/v1/auth/oidc/callback",
})
PUBLIC_EXACT: frozenset[str] = AUTH_PUBLIC_PATHS | {"/api/v1/system/info", "/openapi.json", "/metrics", JWKS_PATH}
PUBLIC_PREFIXES: tuple[str, ...] = ("/api/v1/docs", "/health")


def _matches(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def normalize(path: str) -> str:
    """Strip a single trailing slash (Django style URLs). / Sondaki tek eğik çizgiyi kaldır."""
    return path[:-1] if len(path) > 1 and path.endswith("/") else path


def resolve(path: str) -> str | None:
    """Return the upstream name for ``path``, ``GATEWAY`` for gateway-owned prefixes, or ``None``."""
    if path == JWKS_PATH:
        return "identity"
    for prefix, upstream in _SORTED_ROUTES:
        if _matches(path, prefix):
            return upstream
    return None


def is_internal(path: str) -> bool:
    return _matches(path, "/internal") or "/internal/v1/" in path


def has_dot_segments(path: str) -> bool:
    return any(seg in {".", ".."} for seg in path.split("/"))


def is_public(path: str) -> bool:
    p = normalize(path)
    return p in PUBLIC_EXACT or any(_matches(p, prefix) for prefix in PUBLIC_PREFIXES)


def is_auth_public(path: str) -> bool:
    return normalize(path) in AUTH_PUBLIC_PATHS


def is_api(path: str) -> bool:
    return _matches(path, API_PREFIX)
