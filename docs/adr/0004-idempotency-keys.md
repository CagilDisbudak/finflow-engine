# ADR-0004: Idempotency keys for money-moving requests / Para hareketi isteklerinde idempotency anahtarı

* Status: Accepted · Date: 2026-12-05

## Context
Clients time out and retry. Without protection a retried `POST /payments/transfers` moves money twice.

## Decision
* `Idempotency-Key` is mandatory on transfers, deposits, withdrawals, refunds and reversals (`428` otherwise).
* Keys are scoped by **(authenticated client, operation, key)** and stored in PostgreSQL with a SHA-256
  fingerprint of method + route + canonical body and the full response.
* In one transaction: `INSERT … ON CONFLICT DO NOTHING` the key row → create payment + outbox → store the
  response. A concurrent duplicate blocks on the unique index until the first transaction commits, then
  reads the stored result. Same fingerprint → stored response with `Idempotent-Replayed: true`; different
  fingerprint → `409 IDEMPOTENCY_KEY_REUSED`.
* Retention: 24 h (configurable `IDEMPOTENCY_TTL_HOURS`); a Celery beat job purges expired keys. After expiry
  the key may be reused – clients must not reuse keys for different intents.
* Redis may cache completed responses but is never consulted as the authority.

## Consequences
* ✅ Safe client retries; exactly one payment per key even under concurrent duplicates (tested).
* ⚠️ Storage proportional to request volume within the retention window.

## Türkçe özet
Para hareketi yapan tüm isteklerde `Idempotency-Key` zorunludur. Anahtarlar istemci + işlem + anahtar
kapsamında PostgreSQL'de saklanır; aynı içerik aynı yanıtı döner, farklı içerik `409` alır. Eşzamanlı
yinelenen istekler benzersiz indeks sayesinde ilk işlem bitene kadar bekler. Saklama süresi 24 saattir; Redis
yalnızca önbellektir.
