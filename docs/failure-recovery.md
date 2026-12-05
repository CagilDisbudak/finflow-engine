# Financial Consistency & Failure Recovery / Finansal Tutarlılık ve Hata Kurtarma

## 1. Guarantees / Garantiler
| Guarantee | How it is enforced | Verified by |
|---|---|---|
| Every posting is balanced (INV-1) | service validation + deferred DB trigger | ledger unit/integration + Hypothesis tests, reconciliation `trial_balance` |
| Journal is immutable (INV-3) | `BEFORE UPDATE OR DELETE` triggers | ledger integration tests |
| No duplicate financial movements (INV-4, 7, 8, 10) | idempotency keys, unique references/operation ids, inbox | payment/account/ledger concurrency tests, `duplicate-events` scenario |
| No negative balances (INV-6, 12) | row locks + CHECK constraints in account and ledger DBs | concurrency tests, `concurrent-withdrawals` scenario |
| Completed ⇒ posted (INV-11) | orchestrator completes only after `ledger.posted` + capture | orchestrator tests, reconciliation `completed_without_ledger` |
| Reversals preserve history | compensating entry, original untouched | ledger tests, e2e check |
| Unauthorized access impossible | JWT + role + object-level checks in each service (gateway pre-checks) | authorization tests in every service |

## 2. Failure matrix / Hata matrisi
| Failure | What happens | Recovery | Money impact |
|---|---|---|---|
| Client timeout / retry | Same `Idempotency-Key` returns the original payment | client retries safely | none |
| Payment Service crashes after commit | Payment + outbox committed; client sees a connection error | container restarts; relay publishes; client retries with same key → original result | none |
| Payment Service crashes before commit | Transaction rolled back | client retries (new attempt) | none |
| Kafka broker down | Outboxes accumulate (`/system/outbox`, alert `OutboxBacklogGrowing`) | relays retry with backoff; drain when the broker returns | none (delay only) |
| Ledger Service down | `ledger.post_entry` waits in Kafka / retry topic; saga resends on timeout | ledger comes back; unique reference makes resends safe | funds stay reserved, then captured |
| Duplicate Kafka events | Inbox skips identical event ids; natural keys catch re-sent commands | automatic | none |
| Delayed delivery | Saga waits; timeouts resend idempotently | automatic | none |
| Account capture fails permanently | Saga posts `REV-` reversal, releases reservation, marks FAILED | automatic compensation | net zero, history kept |
| Fraud CRITICAL | FAILED before any reservation | – | none |
| Fraud HIGH | Saga parked (`AWAITING_REVIEW`), no timeout | analyst approves/rejects | none until decided |
| Notification Service down | notifications retried, then DLQ | replay DLQ when fixed | none (non-critical path) |
| Orchestrator restart | state in PostgreSQL; recovery loop resends due commands | automatic | none |
| Stuck saga (max attempts) | `STUCK`, alert + reconciliation discrepancy | admin investigates, `POST /sagas/{id}/retry` | funds remain reserved (safe) |
| Account/ledger drift | reconciliation discrepancy (never auto-fixed) | admin review workflow | flagged for humans |

## 3. The specification's example scenario / Şartnamedeki örnek senaryo
`duplicate-request-timeout` simulation (Admin → Failure Simulation):
1. Account A is funded with $1,000. 2. A $200 transfer to B is requested. 3. The payment service is configured to
respond after 3 s; the client gives up after 1 s (simulated timeout) although the payment was committed.
4. The client retries with the same `Idempotency-Key`. 5. The service returns the original payment
(`Idempotent-Replayed: true`). 6. The saga continues in the background. 7. Exactly one $200 transfer completes
(A = 800, B = 200). 8. The trial balance stays balanced. 9. The payment's status history, saga steps, Kafka
events (Event Explorer, filter by correlation id) and audit log show the complete workflow.

## Türkçe özet
Yukarıdaki tablo her hata türünde sistemin davranışını, kurtarma yolunu ve paraya etkisini gösterir. Temel ilke:
para hareketini doğrudan etkileyen her adım tek bir veritabanı işleminde atomiktir; servisler arası adımlar
outbox, idempotent tüketiciler ve kalıcı saga durumu sayesinde kesintiden sonra kaldığı yerden devam eder. Hiçbir
kesinti para kaybına veya çift transfere yol açmaz; en kötü durumda gecikme olur ve mutabakat bunu raporlar.
