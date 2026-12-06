"""Redis sliding-window rate limiter. / Redis kayan pencere hız sınırlayıcı.

Algorithm / Algoritma: one sorted set per (policy, identity); members are request ids scored by the Redis
server time in microseconds. A single Lua script atomically (1) drops entries older than the window,
(2) counts the rest, (3) records the request only if the count is below the limit. Using ``TIME`` inside
the script keeps several gateway replicas consistent even with clock skew.
Her (politika, kimlik) için bir sıralı küme tutulur; Lua betiği pencere dışındaki kayıtları siler, kalanları
sayar ve sınırın altındaysa isteği kaydeder – hepsi atomik olarak.

Policies / Politikalar:
* ``auth``          – public auth endpoints (register/login/refresh), per client IP (brute-force guard).
* ``payment_write`` – ``POST /api/v1/payments/*``, per principal.
* ``default``       – everything else under ``/api/v1``, per principal (or IP when anonymous).

Fail-open: if Redis is unreachable the request is allowed and the failure is logged (throttled); a small
circuit breaker skips Redis for a few seconds so an outage does not add latency to every request.
Redis erişilemezse istek kabul edilir (fail-open) ve hata loglanır.
"""

from __future__ import annotations

import math
import time
import uuid
from dataclasses import dataclass
from typing import Any

from finflow_common.logging import get_logger
from finflow_common.resilience import CircuitBreaker, CircuitOpenError

from gateway_service import routing
from gateway_service.config import GatewaySettings
from gateway_service.metrics import RATE_LIMIT_ERRORS

log = get_logger(__name__)

SLIDING_WINDOW_LUA = """
if redis.replicate_commands then pcall(redis.replicate_commands) end
local key = KEYS[1]
local window = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member = ARGV[3]
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000000 + tonumber(t[2])
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
local allowed = 0
if count < limit then
  redis.call('ZADD', key, now, member)
  count = count + 1
  allowed = 1
end
redis.call('PEXPIRE', key, math.ceil(window / 1000))
local reset = window
local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
if oldest[2] then reset = window - (now - tonumber(oldest[2])) end
return {allowed, count, reset}
"""


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    limit: int
    window_seconds: float


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_seconds: int
    policy: str
    backend_ok: bool = True

    def headers(self) -> list[tuple[str, str]]:
        if not self.backend_ok:
            return []
        return [
            ("X-RateLimit-Limit", str(self.limit)),
            ("X-RateLimit-Remaining", str(self.remaining)),
            ("X-RateLimit-Reset", str(self.reset_seconds)),
        ]


class RateLimiter:
    def __init__(self, redis: Any, settings: GatewaySettings, *, failure_log_interval: float = 30.0) -> None:
        self.redis = redis
        self.settings = settings
        self.prefix = f"{settings.redis_key_prefix}:rl"
        self._script = redis.register_script(SLIDING_WINDOW_LUA)
        self._breaker = CircuitBreaker("redis-ratelimit", service="gateway", failure_threshold=3, recovery_timeout=5)
        self._last_failure_log = float("-inf")  # monotonic() counts from boot / açılıştan sayar
        self._failure_log_interval = failure_log_interval
        window = settings.rate_limit_window_seconds
        self.policies = {
            "auth": RateLimitPolicy("auth", settings.rate_limit_auth_per_min, window),
            "payment_write": RateLimitPolicy("payment_write", settings.rate_limit_payment_write_per_min, window),
            "default": RateLimitPolicy("default", settings.rate_limit_default_per_min, window),
        }

    def select(self, method: str, path: str, user_id: str | None, client_ip: str) -> tuple[RateLimitPolicy, str]:
        """Pick the most specific policy and the identity it is counted against."""
        if routing.is_auth_public(path):
            return self.policies["auth"], f"ip:{client_ip}"
        identity = f"user:{user_id}" if user_id else f"ip:{client_ip}"
        if method.upper() == "POST" and path.startswith("/api/v1/payments/"):
            return self.policies["payment_write"], identity
        return self.policies["default"], identity

    async def hit(self, policy: RateLimitPolicy, identity: str) -> RateLimitResult:
        window_us = int(policy.window_seconds * 1_000_000)
        key = f"{self.prefix}:{policy.name}:{identity}"
        try:
            self._breaker.before_call()
        except CircuitOpenError:
            return self._fail_open(policy, None)
        try:
            allowed, count, reset_us = await self._script(keys=[key], args=[window_us, policy.limit, uuid.uuid4().hex])
        except Exception as exc:  # noqa: BLE001 - any backend failure → fail open / her arka uç hatasında aç
            self._breaker.record_failure()
            return self._fail_open(policy, exc)
        self._breaker.record_success()
        reset_seconds = max(1, math.ceil(int(reset_us) / 1_000_000))
        return RateLimitResult(
            allowed=bool(int(allowed)),
            limit=policy.limit,
            remaining=max(0, policy.limit - int(count)),
            reset_seconds=reset_seconds,
            policy=policy.name,
        )

    def _fail_open(self, policy: RateLimitPolicy, exc: Exception | None) -> RateLimitResult:
        RATE_LIMIT_ERRORS.inc()
        now = time.monotonic()
        if exc is not None and now - self._last_failure_log >= self._failure_log_interval:
            self._last_failure_log = now
            log.warning("rate_limiter_unavailable_fail_open", error=f"{exc.__class__.__name__}: {exc}")
        return RateLimitResult(True, policy.limit, policy.limit, 0, policy.name, backend_ok=False)
