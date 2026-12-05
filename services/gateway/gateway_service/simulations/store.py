"""Simulation run storage in Redis (24 h TTL). / Simülasyon çalıştırmalarının Redis'te saklanması (24 saat).

Keys / Anahtarlar:
* ``<prefix>:sim:run:<run_id>`` – JSON run document (expires after ``SIMULATION_RUN_TTL_SECONDS``)
* ``<prefix>:sim:runs``         – sorted set of run ids by start time (recent-runs listing)
* ``<prefix>:sim:lock``         – holder run id; only one scenario may run at a time because scenarios
  set global fault flags. / Senaryolar global hata bayrakları kullandığı için aynı anda tek senaryo çalışır.
"""

from __future__ import annotations

import json
import time
from typing import Any

RELEASE_LOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return value.decode() if isinstance(value, bytes) else str(value)


class RunStore:
    def __init__(self, redis: Any, prefix: str, ttl_seconds: int, max_listed: int = 50) -> None:
        self.redis = redis
        self.ttl = ttl_seconds
        self.max_listed = max_listed
        self.base = f"{prefix}:sim"
        self.index_key = f"{self.base}:runs"
        self.lock_key = f"{self.base}:lock"
        self._release = redis.register_script(RELEASE_LOCK_LUA)

    def run_key(self, run_id: str) -> str:
        return f"{self.base}:run:{run_id}"

    async def save(self, run: dict[str, Any]) -> None:
        now = time.time()
        async with self.redis.pipeline(transaction=True) as pipe:
            pipe.set(self.run_key(run["run_id"]), json.dumps(run, default=str), ex=self.ttl)
            pipe.zadd(self.index_key, {run["run_id"]: run.get("started_ts", now)})
            pipe.zremrangebyscore(self.index_key, "-inf", now - self.ttl)
            pipe.expire(self.index_key, self.ttl)
            await pipe.execute()

    async def get(self, run_id: str) -> dict[str, Any] | None:
        raw = _text(await self.redis.get(self.run_key(run_id)))
        return json.loads(raw) if raw else None

    async def list(self, limit: int | None = None) -> list[dict[str, Any]]:
        ids = [_text(i) for i in await self.redis.zrevrange(self.index_key, 0, (limit or self.max_listed) - 1)]
        if not ids:
            return []
        docs = await self.redis.mget([self.run_key(i) for i in ids if i])
        result = []
        for raw in docs:
            text = _text(raw)
            if not text:
                continue
            run = json.loads(text)
            steps = run.pop("steps", [])
            verification = run.pop("verification", None) or {}
            run["step_count"] = len(steps)
            run["verification_passed"] = verification.get("passed")
            result.append(run)
        return result

    async def acquire_lock(self, run_id: str, ttl_seconds: int) -> bool:
        return bool(await self.redis.set(self.lock_key, run_id, nx=True, ex=ttl_seconds))

    async def lock_holder(self) -> str | None:
        return _text(await self.redis.get(self.lock_key))

    async def release_lock(self, run_id: str) -> None:
        await self._release(keys=[self.lock_key], args=[run_id])
