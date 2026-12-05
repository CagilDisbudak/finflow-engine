# ADR-0005: Redis is not the financial source of truth / Redis finansal doğruluk kaynağı değildir

* Status: Accepted · Date: 2026-12-05

## Context
Redis is fast and offers locks (`SET NX PX`, Redlock), so it is tempting to use it for balances,
idempotency or double-spend protection.

## Decision
Redis is used only for: gateway rate limiting, short-lived caches, Celery broker, simulation run state and
failure-injection flags. All financial correctness lives in PostgreSQL (constraints, row locks, unique keys).

## Rationale
* Redis persistence is asynchronous (AOF `everysec` / RDB): an acknowledged write can be lost on crash.
* Replication is asynchronous; failover can lose writes and resurrect old values.
* Distributed locks based on time (TTL) are unsafe under GC pauses, clock drift or network partitions: two
  holders can believe they own the lock. Without fencing tokens checked by the storage, a lock cannot prevent
  a double spend.
* PostgreSQL already provides atomic, durable, serializable-enough primitives (`SELECT … FOR UPDATE`,
  `CHECK`, `UNIQUE`) exactly where the money is.

## Consequences
* ✅ Losing Redis degrades performance or rate limiting (fail-open) but never correctness.
* ⚠️ Slightly higher database load for idempotency lookups (acceptable; indexed).

## Türkçe özet
Redis yalnızca hız sınırlama, önbellek, Celery aracısı, simülasyon durumu ve hata bayrakları için kullanılır.
Asenkron kalıcılık ve replikasyon nedeniyle onaylanmış yazmalar kaybolabilir; TTL tabanlı kilitler duraklama ve
ağ bölünmelerinde güvenli değildir. Finansal doğruluk tamamen PostgreSQL kısıtları ve satır kilitleriyle sağlanır.
