"""Controlled failure injection for the demo environment.

Demo ortamı için kontrollü hata enjeksiyonu. Only active when ``CHAOS_ENABLED=true``.
Yalnızca ``CHAOS_ENABLED=true`` iken etkindir; üretimde asla açılmamalıdır.

Faults are Redis keys ``chaos:<service>:<fault>`` holding a string value (e.g. ``"1"`` or ``"3000"``),
usually with a TTL so a forgotten fault expires on its own.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Any

KNOWN_FAULTS: dict[str, str] = {
    "crash_after_commit": "Process exits right after committing a request (before responding).",
    "delay_ms": "Delay every API response by N milliseconds (simulated network timeout).",
    "unavailable": "Service rejects work: API returns 503 and consumers raise retryable errors.",
    "fail_capture": "Account capture fails permanently (forces saga compensation).",
    "fail_publish": "Outbox relay cannot reach Kafka (simulated broker interruption).",
    "outbox_delay_ms": "Outbox relay waits N ms before publishing (delayed event delivery).",
    "duplicate_publish": "Outbox relay publishes every message twice (duplicate events).",
    "fail_processing": "Consumer handlers fail (e.g. notification outage).",
    "force_fraud_decision": "Fraud service returns the given decision (APPROVE/REVIEW/REJECT).",
}


def chaos_enabled() -> bool:
    return os.getenv("CHAOS_ENABLED", "false").lower() in {"1", "true", "yes"}


class Chaos:
    """Reads fault flags with a short cache. / Hata bayraklarını kısa önbellekle okur."""

    def __init__(
        self, service: str, redis_url: str | None = None, *, ttl_cache: float = 1.0, client: Any | None = None
    ) -> None:
        self.service = service
        self.enabled = chaos_enabled() or client is not None
        self._client = client
        # All services must read flags from the same Redis DB as the gateway writes them to.
        # Tüm servisler bayrakları gateway'in yazdığı aynı Redis veritabanından okumalıdır.
        # CHAOS_REDIS_URL (deployment setting) wins over a service's own Redis URL.
        self._redis_url = (
            os.getenv("CHAOS_REDIS_URL") or redis_url or os.getenv("REDIS_URL", "redis://localhost:6379/0")
        )
        self._cache: dict[str, tuple[float, str | None]] = {}
        self._ttl = ttl_cache
        self._lock = threading.Lock()

    def _redis(self) -> Any:
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(self._redis_url, socket_timeout=0.5, decode_responses=True)
        return self._client

    def value(self, fault: str) -> str | None:
        if not self.enabled:
            return None
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(fault)
            if cached and now - cached[0] < self._ttl:
                return cached[1]
        try:
            raw = self._redis().get(f"chaos:{self.service}:{fault}")
            val = raw.decode() if isinstance(raw, bytes) else raw
        except Exception:
            val = None  # chaos must never break the service / chaos servisi asla bozmamalı
        with self._lock:
            self._cache[fault] = (now, val)
        return val

    def active(self, fault: str) -> bool:
        val = self.value(fault)
        return bool(val) and val not in {"0", "false"}

    def delay(self, fault: str = "delay_ms") -> None:
        val = self.value(fault)
        if val:
            try:
                time.sleep(min(int(val), 60_000) / 1000)
            except ValueError:
                pass


class ChaosController:
    """Write-side used by the gateway's simulation API. / Gateway simülasyon API'sinin yazma tarafı."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def set(self, service: str, fault: str, value: str = "1", ttl_seconds: int = 300) -> None:
        if fault not in KNOWN_FAULTS:
            raise ValueError(f"Unknown fault {fault}")
        self.client.set(f"chaos:{service}:{fault}", value, ex=ttl_seconds)

    def clear(self, service: str | None = None, fault: str | None = None) -> int:
        pattern = f"chaos:{service or '*'}:{fault or '*'}"
        keys = list(self.client.scan_iter(pattern))
        return int(self.client.delete(*keys)) if keys else 0

    def list_active(self) -> list[dict[str, Any]]:
        result = []
        for key in self.client.scan_iter("chaos:*"):
            k = key.decode() if isinstance(key, bytes) else key
            _, service, fault = k.split(":", 2)
            val = self.client.get(k)
            result.append(
                {
                    "service": service,
                    "fault": fault,
                    "value": val.decode() if isinstance(val, bytes) else val,
                    "ttl_seconds": self.client.ttl(k),
                }
            )
        return sorted(result, key=lambda r: (r["service"], r["fault"]))
