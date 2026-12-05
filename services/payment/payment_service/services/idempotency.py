"""Database-backed idempotent request execution (FR-IDEM-1…6, INV-8).

Veritabanı destekli idempotent istek yürütme (FR-IDEM-1…6, INV-8).

Algorithm, all in ONE transaction / Algoritma, tamamı TEK işlemde:

1. ``INSERT INTO idempotency_keys … ON CONFLICT (client_id, operation, key) DO NOTHING``.
   A concurrent transaction holding the same key makes PostgreSQL block this statement until it ends.
   Aynı anahtarı tutan eşzamanlı işlem varsa PostgreSQL bu ifadeyi o işlem bitene kadar bekletir.
2. Inserted → run the business work (payment + history + outbox + audit), store the response, commit.
   Eklendiyse → iş mantığını çalıştır, yanıtı sakla, commit et.
3. Conflict → ``SELECT … FOR UPDATE``; different fingerprint → ``409 IDEMPOTENCY_KEY_REUSED``; otherwise
   return the stored response (``Idempotent-Replayed: true``). An expired, not yet purged row is re-armed.
   Çakışma → kilitli oku; farklı parmak izi → 409; aksi halde saklanan yanıtı döndür.

Failed requests (4xx business errors, crashes before commit) roll back the whole transaction, so the key
is never "burned" by an error. Redis only caches committed responses; PostgreSQL stays authoritative.
Hatalı istekler tüm işlemi geri alır; anahtar boşa harcanmaz. Redis yalnızca önbellektir.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from sqlalchemy.orm import Session, sessionmaker

from finflow_common.errors import ApiError, ErrorCode
from finflow_common.logging import get_logger
from payment_service.repositories import IdempotencyRecord, IdempotencyRepository

log = get_logger(__name__)

#: ``work(session) -> (http_status, json_body, resource_id)``
WorkResult = tuple[int, dict[str, Any], uuid.UUID | None]
Work = Callable[[Session], WorkResult]


@dataclass(frozen=True)
class IdempotencyScope:
    """Key scope = (authenticated client, operation, key) + request fingerprint (FR-IDEM-5)."""

    client_id: uuid.UUID
    operation: str
    key: str
    fingerprint: str

    @property
    def cache_key(self) -> str:
        return f"{self.client_id}:{self.operation}:{self.key}"


@dataclass(frozen=True)
class IdempotentResult:
    status_code: int
    body: dict[str, Any]
    replayed: bool
    resource_id: uuid.UUID | None = None


@dataclass(frozen=True)
class CachedResponse:
    fingerprint: str
    status_code: int
    body: dict[str, Any]
    resource_id: uuid.UUID | None


class ResponseCache(Protocol):
    def get(self, scope: IdempotencyScope) -> CachedResponse | None: ...

    def set(self, scope: IdempotencyScope, response: CachedResponse, ttl_seconds: int) -> None: ...


class RedisResponseCache:
    """Optional Redis cache of committed responses; every Redis failure degrades to a cache miss.

    İsteğe bağlı Redis önbelleği; her Redis hatası önbellek ıskası olarak ele alınır.
    """

    def __init__(self, redis_url: str | None = None, *, client: Any | None = None,
                 prefix: str = "payment:idem") -> None:
        self._redis_url = redis_url
        self._client = client
        self.prefix = prefix

    def _redis(self) -> Any:
        if self._client is None:
            import redis

            self._client = redis.Redis.from_url(self._redis_url or "redis://localhost:16379/3",
                                                socket_timeout=0.3, socket_connect_timeout=0.3,
                                                decode_responses=True)
        return self._client

    def _key(self, scope: IdempotencyScope) -> str:
        return f"{self.prefix}:{scope.cache_key}"

    def get(self, scope: IdempotencyScope) -> CachedResponse | None:
        try:
            raw = self._redis().get(self._key(scope))
            if not raw:
                return None
            data = json.loads(raw)
            rid = data.get("resource_id")
            return CachedResponse(data["fingerprint"], int(data["status_code"]), data["body"],
                                  uuid.UUID(rid) if rid else None)
        except Exception as exc:  # noqa: BLE001 - the cache must never break a request
            log.warning("idempotency_cache_get_failed", error=str(exc))
            return None

    def set(self, scope: IdempotencyScope, response: CachedResponse, ttl_seconds: int) -> None:
        data = {"fingerprint": response.fingerprint, "status_code": response.status_code, "body": response.body,
                "resource_id": str(response.resource_id) if response.resource_id else None}
        try:
            self._redis().set(self._key(scope), json.dumps(data, separators=(",", ":")), ex=max(1, ttl_seconds))
        except Exception as exc:  # noqa: BLE001
            log.warning("idempotency_cache_set_failed", error=str(exc))


class IdempotencyService:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        ttl_hours: int = 24,
        cache: ResponseCache | None = None,
        cache_ttl_seconds: int = 3600,
        after_commit: Callable[[], None] | None = None,
        max_attempts: int = 3,
    ) -> None:
        self.session_factory = session_factory
        self.ttl = timedelta(hours=ttl_hours)
        self.cache = cache
        self.cache_ttl_seconds = cache_ttl_seconds
        self.after_commit = after_commit
        self.max_attempts = max_attempts

    def execute(self, scope: IdempotencyScope, work: Work) -> IdempotentResult:
        """Run ``work`` at most once per scope; replay the stored response afterwards.

        ``work`` kapsam başına en fazla bir kez çalışır; sonrasında saklanan yanıt tekrar döndürülür.
        """
        cached = self._from_cache(scope)
        if cached is not None:
            return cached
        for _ in range(self.max_attempts):
            outcome = self._attempt(scope, work)
            if outcome is not None:
                break
        else:  # pragma: no cover - needs a purge racing the same key several times in a row
            raise ApiError(ErrorCode.CONFLICT, "Idempotency key is being recycled, please retry")
        result, expires_at = outcome
        if not result.replayed and self.after_commit is not None:
            # Committed but not yet answered: the chaos hook may terminate the process here.
            # Commit edildi ama yanıtlanmadı: chaos kancası süreci burada sonlandırabilir.
            self.after_commit()
        self._to_cache(scope, result, expires_at)
        return result

    def _attempt(self, scope: IdempotencyScope, work: Work) -> tuple[IdempotentResult, datetime] | None:
        with self.session_factory() as session, session.begin():
            repo = IdempotencyRepository(session)
            expires_at = repo.insert_if_absent(scope.client_id, scope.operation, scope.key, scope.fingerprint,
                                               self.ttl)
            if expires_at is None:
                record = repo.lock(scope.client_id, scope.operation, scope.key)
                if record is None:
                    return None  # purged between INSERT and SELECT → try the INSERT again
                if not record.expired:
                    return self._replay(scope, record), record.expires_at
                log.info("idempotency_key_rearmed", operation=scope.operation)
                expires_at = repo.restart(scope.client_id, scope.operation, scope.key, scope.fingerprint, self.ttl)
            status_code, body, resource_id = work(session)
            repo.complete(scope.client_id, scope.operation, scope.key, status=status_code, body=body,
                          resource_id=resource_id)
            return IdempotentResult(status_code, body, replayed=False, resource_id=resource_id), expires_at

    @staticmethod
    def _replay(scope: IdempotencyScope, record: IdempotencyRecord) -> IdempotentResult:
        if record.request_fingerprint != scope.fingerprint:
            raise ApiError(ErrorCode.IDEMPOTENCY_KEY_REUSED,
                           "Idempotency-Key was already used with a different request",
                           details={"operation": scope.operation})
        if record.response_status is None or record.response_body is None:  # pragma: no cover - defensive
            # Responses are stored in the creating transaction, so this only happens on manual tampering.
            raise ApiError(ErrorCode.CONFLICT, "A request with this Idempotency-Key is still being processed")
        return IdempotentResult(record.response_status, record.response_body, replayed=True,
                                resource_id=record.resource_id)

    def _from_cache(self, scope: IdempotencyScope) -> IdempotentResult | None:
        if self.cache is None:
            return None
        hit = self.cache.get(scope)
        if hit is None:
            return None
        if hit.fingerprint != scope.fingerprint:
            raise ApiError(ErrorCode.IDEMPOTENCY_KEY_REUSED,
                           "Idempotency-Key was already used with a different request",
                           details={"operation": scope.operation})
        return IdempotentResult(hit.status_code, hit.body, replayed=True, resource_id=hit.resource_id)

    def _to_cache(self, scope: IdempotencyScope, result: IdempotentResult, expires_at: datetime) -> None:
        if self.cache is None:
            return
        remaining = int((expires_at - datetime.now(UTC)).total_seconds())
        ttl = min(self.cache_ttl_seconds, remaining)
        if ttl <= 0:
            return
        self.cache.set(scope, CachedResponse(scope.fingerprint, result.status_code, result.body, result.resource_id),
                       ttl)

    def purge_expired(self, batch_size: int = 5000) -> int:
        """Delete expired keys in batches (Celery beat, hourly). / Süresi dolan anahtarları gruplar halinde siler."""
        total = 0
        while True:
            with self.session_factory() as session, session.begin():
                deleted = IdempotencyRepository(session).purge_expired(batch_size)
            total += deleted
            if deleted < batch_size:
                break
        if total:
            log.info("idempotency_keys_purged", count=total)
        return total
