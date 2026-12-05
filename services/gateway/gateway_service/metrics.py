"""Gateway-specific Prometheus metrics. / Gateway'e özgü Prometheus metrikleri."""

from __future__ import annotations

from prometheus_client import Counter, Histogram

UPSTREAM_REQUESTS = Counter(
    "finflow_gateway_upstream_requests_total",
    "Requests proxied to upstream services",
    ["upstream", "method", "status"],
)
UPSTREAM_LATENCY = Histogram(
    "finflow_gateway_upstream_latency_seconds",
    "Time until upstream response headers arrive",
    ["upstream"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30),
)
RATE_LIMITED = Counter("finflow_gateway_rate_limited_total", "Requests rejected by the rate limiter", ["policy"])
RATE_LIMIT_ERRORS = Counter(
    "finflow_gateway_rate_limit_backend_errors_total", "Rate limiter backend (Redis) failures – request allowed"
)
AUTH_FAILURES = Counter("finflow_gateway_auth_failures_total", "JWT pre-verification failures", ["code"])
SIMULATION_RUNS = Counter(
    "finflow_gateway_simulation_runs_total", "Failure simulation runs by outcome", ["scenario", "status"]
)
