# Payment Service / Ödeme Servisi

FastAPI + SQLAlchemy 2 + Alembic + Celery · port **8803** · database `finflow_payment` · consumer group
`payment-service`. Educational simulation: it never moves real money.
Eğitim amaçlı simülasyondur, gerçek para hareket ettirmez.

Contracts: `ARCHITECTURE.md` §5 (lifecycle), §6 (saga), §9 (payment db) and `docs/api.md` §3.

## Responsibilities / Sorumluluklar

* Public payment API: transfers (destination by id or account number; wallet → wallet becomes
  `WALLET_TRANSFER`), deposits, withdrawals, refunds, reversals, cancellation, list and detail.
* **Idempotency** for every money-moving `POST` (policy below).
* Lifecycle **state machine** (`payment_service/domain/state_machine.py`): the only way to change a status.
  Every transition appends `payment_status_history` (append-only, enforced by a DB trigger) and writes
  `payment.status_changed` plus the specific lifecycle event to the outbox in the same transaction.
* **Scheduled transfers**: dispatched by Celery beat every 15 s (`FOR UPDATE SKIP LOCKED`).
* Kafka consumer: `payment.transition_status` (from the orchestrator), `account.created` and
  `account.status_changed` (feed the `account_directory` projection).

## Runtime roles / Çalışma rolleri

```
entrypoint.sh api      # alembic upgrade head + uvicorn payment_service.main:app (port 8803)
entrypoint.sh worker   # python -m payment_service.worker → Kafka consumer + outbox relay
entrypoint.sh celery   # celery -A payment_service.celery_app worker -B (scheduled dispatch + purge)
entrypoint.sh migrate  # alembic upgrade head
```

Main environment variables (plus the common ones in `docs/development/service-conventions.md` §5):

| Variable | Default | Meaning |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://…/finflow_payment` | payment database |
| `REDIS_URL` | `redis://localhost:16379/3` | idempotency response cache, chaos flags, Celery broker |
| `ACCOUNT_SERVICE_URL` | `http://localhost:8802` | fallback for accounts missing from the projection (empty = disabled) |
| `IDEMPOTENCY_TTL_HOURS` | `24` | retention of idempotency keys |
| `IDEMPOTENCY_CACHE_ENABLED` | `true` | Redis cache of committed responses (optimisation only) |
| `CUSTOMER_DEPOSIT_LIMIT` | `50000.00` | maximum single deposit by a customer |
| `SCHEDULED_DISPATCH_INTERVAL_SECONDS` | `15` | Celery beat period for scheduled transfers |
| `CHAOS_ENABLED` | `false` | enables `chaos:payment:*` faults (`crash_after_commit`, `delay_ms`, `unavailable`, …) |

## API summary / API özeti

| Method & path | Roles | Notes |
|---|---|---|
| `POST /api/v1/payments/transfers` | CUSTOMER | `Idempotency-Key`; `202` |
| `POST /api/v1/payments/deposits` | CUSTOMER (own, ≤ 50,000.00), OPERATOR, ADMIN | `Idempotency-Key`; `202` |
| `POST /api/v1/payments/withdrawals` | CUSTOMER (own) | `Idempotency-Key`; `202` |
| `GET /api/v1/payments` | customer (initiated or touching own accounts), staff | `status` (comma list), `payment_type`, `account_id`, `initiator_id`, `date_from`, `date_to`, `search`, `ordering`, `page`, `page_size` |
| `GET /api/v1/payments/{id}` | owner, staff | includes `status_history` |
| `POST /api/v1/payments/{id}/cancel` | initiator, OPERATOR, ADMIN | `200` cancelled · `202` cancellation requested · `409 PAYMENT_NOT_CANCELLABLE` |
| `POST /api/v1/payments/{id}/reverse` | OPERATOR, ADMIN | `Idempotency-Key`; COMPLETED and never refunded → `202 REVERSING` |
| `POST /api/v1/payments/{id}/refund` | owner of the original destination | `Idempotency-Key`; `422 REFUND_EXCEEDS_ORIGINAL` |
| `GET /internal/v1/payments/pending` · `/completed` · `/internal/v1/outbox/stats` | `X-Internal-Token` | reconciliation / gateway |

Amounts are JSON **strings** (`"200.00"`); JSON numbers – integers included – are rejected with `400`.
Request-time checks use the `account_directory` projection (fallback: Account Service internal API);
balances are **not** checked here, the saga's fund reservation is authoritative.

### Cancellation / İptal
* `CREATED` and not yet dispatched (scheduled) → `CANCELLED` immediately (`200`).
* dispatched `CREATED`, `VALIDATING`, `FRAUD_CHECK`, `FUNDS_RESERVED` → `cancellation_requested = true` and
  `payment.cancellation_requested` (`202`); the orchestrator cancels at the next step boundary. Repeated
  requests are no-ops.
* already `CANCELLED` → `200` (idempotent); `PROCESSING` and later → `409 PAYMENT_NOT_CANCELLABLE`.

### Refunds and reversals / İadeler ve ters kayıtlar
* Refunds lock the original row (`SELECT … FOR UPDATE`), require `refunded_amount + amount ≤ amount`
  (also a DB `CHECK`), create a `REFUND` payment from the original destination to the original source and
  increment `refunded_amount` immediately. If the refund later ends `FAILED`, `CANCELLED` or `REVERSED`, the
  amount is given back (lock order: refund row → original row).
* Reversal: OPERATOR/ADMIN, only `COMPLETED` payments with `refunded_amount = 0` → `REVERSING` +
  `payment.reversal_requested`. The orchestrator answers `REVERSED` or `COMPLETED` (reversal failed).

## Idempotency policy (FR-IDEM)

1. **Header.** `Idempotency-Key` is required on `POST /transfers`, `/deposits`, `/withdrawals`,
   `/{id}/refund` and `/{id}/reverse`. Missing → `428 IDEMPOTENCY_KEY_REQUIRED`. Format: 8–128 characters
   of `[A-Za-z0-9_-:.]`, otherwise `400 VALIDATION_ERROR`. Authentication (`401`) and role (`403`) checks run
   first.
2. **Scope.** A key is scoped by *(authenticated user id, operation, key)* — `UNIQUE(client_id, operation,
   key)`. Operations: `transfer.create`, `deposit.create`, `withdrawal.create`, `payment.refund:<payment id>`,
   `payment.reverse:<payment id>`. Two users (or two operations) may use the same key independently.
3. **Fingerprint.** SHA-256 of the canonical JSON `{"method", "route" (template), "body"}` where `body` is the
   validated, normalised request (e.g. `"100.0"` ≡ `"100.00"`, `"usd"` ≡ `"USD"`).
4. **One transaction.** `INSERT … ON CONFLICT DO NOTHING` on the key row; if inserted → create the payment,
   history, outbox events and audit record, store the response (status + body) → `COMMIT` → `202`.
   On conflict → `SELECT … FOR UPDATE` (blocks until a concurrent first request commits) → fingerprint
   mismatch → `409 IDEMPOTENCY_KEY_REUSED`; otherwise the **stored** response is returned with
   `Idempotent-Replayed: true` (the original body, even if the payment has progressed since — poll
   `GET /payments/{id}` for the current status).
5. **Errors do not consume a key.** Validation and business errors (`4xx`) roll the whole transaction back,
   so nothing is stored and the client may correct the request and retry with the same key.
6. **Crashes.** The response is committed together with the payment. If the process dies after `COMMIT` but
   before answering (chaos fault `crash_after_commit`), the client's retry with the same key receives the
   stored response — no duplicate payment.
7. **Retention.** `expires_at = created_at + IDEMPOTENCY_TTL_HOURS` (default **24 h**). Celery beat purges
   expired rows hourly in batches. An expired row that has not been purged yet is re-armed for the new request
   (treated as a fresh key).
8. **Redis is an optimisation only.** Committed responses are cached in Redis DB 3
   (`payment:idem:<user>:<operation>:<key>`, TTL ≤ 1 h and ≤ the remaining DB retention). Cache hits are
   checked against the fingerprint; any Redis failure falls back to PostgreSQL, which stays authoritative.

## Idempotency politikası (FR-IDEM)

1. **Başlık.** `Idempotency-Key`, para hareketi yapan tüm `POST` uçlarında zorunludur (`/transfers`,
   `/deposits`, `/withdrawals`, `/{id}/refund`, `/{id}/reverse`). Eksikse `428 IDEMPOTENCY_KEY_REQUIRED`;
   biçim 8–128 karakter `[A-Za-z0-9_-:.]`, aksi halde `400 VALIDATION_ERROR`. Önce kimlik (`401`) ve rol
   (`403`) kontrolleri yapılır.
2. **Kapsam.** Anahtar *(kimliği doğrulanmış kullanıcı, işlem, anahtar)* üçlüsüyle sınırlıdır —
   `UNIQUE(client_id, operation, key)`. Farklı kullanıcılar veya işlemler aynı anahtarı bağımsız kullanabilir.
3. **Parmak izi.** `{"method", "route" (şablon), "body"}` kanonik JSON'unun SHA-256 özeti; gövde doğrulanmış ve
   normalleştirilmiş istektir (`"100.0"` ≡ `"100.00"`).
4. **Tek işlem.** Anahtar satırı `INSERT … ON CONFLICT DO NOTHING` ile eklenir; eklendiyse ödeme, durum geçmişi,
   outbox olayları ve denetim kaydı oluşturulur, yanıt saklanır → `COMMIT` → `202`. Çakışmada
   `SELECT … FOR UPDATE` (eşzamanlı ilk istek commit edene kadar bekler); parmak izi farklıysa
   `409 IDEMPOTENCY_KEY_REUSED`, aynıysa **saklanan** yanıt `Idempotent-Replayed: true` başlığıyla döner.
5. **Hatalar anahtarı tüketmez.** Doğrulama ve iş kuralı hataları tüm işlemi geri alır; istemci isteği düzeltip
   aynı anahtarla tekrar deneyebilir.
6. **Çökmeler.** Yanıt ödemeyle birlikte commit edilir. Süreç commit sonrası, yanıt vermeden ölürse
   (`crash_after_commit`), aynı anahtarla yapılan yeniden deneme saklanan yanıtı alır — mükerrer ödeme oluşmaz.
7. **Saklama süresi.** `expires_at = created_at + IDEMPOTENCY_TTL_HOURS` (varsayılan **24 saat**). Celery beat
   süresi dolan kayıtları saatte bir siler. Süresi dolmuş ama henüz silinmemiş kayıt yeni istek için yeniden
   kullanılır.
8. **Redis yalnızca optimizasyondur.** Commit edilmiş yanıtlar Redis DB 3'te önbelleğe alınır; her Redis hatası
   PostgreSQL'e geri düşer. Belirleyici kaynak her zaman PostgreSQL'dir.

## Tests / Testler

```
cd services/payment && ../../.venv/bin/python -m pytest --cov=payment_service
```

Integration tests create and drop the database `test_payment` on the dev PostgreSQL
(`TEST_DB_ADMIN_URL`, default `postgresql+psycopg://finflow:finflow@localhost:15432/finflow`) and apply the
Alembic migrations. Redis tests use DB 3 with a random key prefix. Concurrency tests (`-m concurrency`) run a
real uvicorn server on a random port and fire simultaneous requests from threads.
Entegrasyon testleri gerçek PostgreSQL üzerinde `test_payment` veritabanını oluşturur ve siler.
