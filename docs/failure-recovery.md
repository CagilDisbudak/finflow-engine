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

## 4. Runbook: outbox rows that became FAILED / Runbook: FAILED olan outbox satırları
A row turns `FAILED` after 20 publish attempts (≈ 15 min of backoff) – in practice only during a long broker outage.
Reconciliation reports it (`outbox_backlog`, severity HIGH) on every run until an operator decides. **Never decide
by event type alone – check what the row's payment / saga actually reached:**

```bash
# list (dry run is the default for every command; nothing changes without --apply)
docker compose exec orchestrator-worker python -m finflow_common.outbox.admin list
```

| Situation | Decision | Command |
|---|---|---|
| The effect is still missing (e.g. a status command the payment never applied, a notification never sent) | **requeue** – consumers are idempotent, and the relay holds back later rows of the same key until it is published | `… admin requeue --ids <ids> --apply` |
| The effect already happened through a resend with a new event id (saga completed, ledger posted, reservation captured, later saga state projected) | **discard** – re-publishing would deliver a stale command | `… admin discard --ids <ids> --reason "<why>" --apply` |

`discard` sets `DISCARDED` and keeps the original error behind the reason in `last_error`; both commands log an
audit line (`outbox_rows_discarded` / `outbox_rows_requeued`).

**Worked example (2026-12-06).** While the Docker VM ran out of memory Kafka was OOM-killed 16 times; 30
orchestrator rows became `FAILED`. Checking every row against the payment, ledger, account and notification
databases showed: 26 were superseded (their sagas had completed through resends) → discarded; 2 `PAYMENT_COMPLETED`
notifications had never been sent → requeued; and 2 payments were stuck in `FRAUD_CHECK` although their sagas,
ledger postings and captures were complete, because their `FUNDS_RESERVED` command had failed while the later
`PROCESSING`/`COMPLETED` commands were published and rejected as invalid transitions (DLQ). The failed command was
requeued and the two later ones re-published in order → both payments `COMPLETED`, money unchanged. The relay now
holds back later rows of a key whose earlier row is still in backoff, which prevents this situation.

## 5. Real network faults (Toxiproxy) / Gerçek ağ hataları (Toxiproxy)
The failure lab flips in-process flags; `docker-compose.chaos.yml` adds real TCP faults. It puts a Toxiproxy
container between the ledger and its database (`ledger_db`), the payment service and its database (`payment_db`),
and the payment service and the account API (`account_api`), then `scripts/network_chaos.py` injects faults through
the Toxiproxy API (`localhost:18474`):

| Scenario | Fault | Expected behaviour (asserted) |
|---|---|---|
| ledger-db-latency | 800 ms ± 200 ms on every ledger DB round trip | all transfers complete; exactly one balanced entry each |
| ledger-db-outage | the ledger loses its database for 20 s mid-flight | nothing completes during the outage; saga retries carry every transfer through afterwards |
| account-api-hang | the account API answers after 30 s (client timeout 3 s) | payment answers 503 after the timeout instead of hanging; recovers as soon as the network does |
| payment-db-resets | connections to the payment DB are reset after 50 ms | the client retries with the same `Idempotency-Key` → exactly one payment |

After all scenarios: trial balance balanced, no negative balance. Run it locally with `make chaos-up` and
`make chaos-network`; CI runs the same job nightly (and on demand) followed by the 39 end-to-end checks through the
proxies. Note: Toxiproxy's `timeout` toxic with `timeout: 0` closes the connection immediately in 2.12, so a hung
dependency is simulated with a 30 s latency toxic.

## 6. CDC operations / CDC işletimi
| Situation | What happens / what to do |
|---|---|
| Kafka Connect down | Rows stay `PENDING` (the sweeper confirms nothing); the slot retains WAL; `outbox_backlog` reports it. Restart Connect – it resumes from the slot. |
| Connector deleted, slot kept | WAL grows until `max_slot_wal_keep_size` (2 GB) invalidates the slot → `make cdc-down` and `make cdc-up` (the new connector snapshots the PENDING rows). |
| Switching back to the relays | `make cdc-down` (stop → delete offsets → delete connector → drop slot), then the relays publish whatever is still `PENDING`. |
| Postgres refuses to start after `cdc-down` | A logical slot survived (`wal_level=replica` is not allowed then): start with the CDC override and run `make cdc-down` again. |

## 7. Runbook: `event_sourced_balances` is HIGH / Runbook: `event_sourced_balances` HIGH
The event-sourced model disagrees with the account service on accounts without an in-flight payment.
1. Find the missing facts: compare `balance_movements` (account DB) with `account_events` (reporting DB) for one
   account; if the events are still in the event log or in Kafka, replay them (`account_streams backfill` is
   idempotent).
2. If no event source holds that history any more, append a correction – never rewrite the stream:
   `docker compose exec reporting-worker python manage.py account_streams correct --report <report-id>
   --reason "<why>"` (dry run), check that the deltas make sense (internal transfers net to 0.00), then `--apply`.
   The facts appear as *Correction* in the account's stream (reason on hover).

## Türkçe özet
Yukarıdaki tablo her hata türünde sistemin davranışını, kurtarma yolunu ve paraya etkisini gösterir. Temel ilke:
para hareketini doğrudan etkileyen her adım tek bir veritabanı işleminde atomiktir; servisler arası adımlar
outbox, idempotent tüketiciler ve kalıcı saga durumu sayesinde kesintiden sonra kaldığı yerden devam eder. Hiçbir
kesinti para kaybına veya çift transfere yol açmaz; en kötü durumda gecikme olur ve mutabakat bunu raporlar.

**FAILED outbox satırları (runbook):** Uzun bir broker kesintisinde 20 denemeden sonra satır `FAILED` olur ve
mutabakat bunu her çalıştırmada raporlar. Karar olay türüne göre değil, ödemenin/saganın gerçekte ulaştığı duruma
göre verilir: etki hâlâ eksikse `requeue` (tüketiciler idempotenttir), etki yeniden gönderimle zaten gerçekleştiyse
`discard` (gerekçe zorunlu). Tüm komutlar `--apply` verilmedikçe önizlemedir:
`docker compose exec orchestrator-worker python -m finflow_common.outbox.admin list`.

**Gerçek ağ hataları (Toxiproxy):** `docker-compose.chaos.yml` defter↔veritabanı, ödeme↔veritabanı ve ödeme↔hesap
API'si arasına Toxiproxy koyar; `scripts/network_chaos.py` dört senaryo çalıştırır: defter DB gecikmesi (800 ms),
defter DB'nin 20 sn kesilmesi, 30 sn geç yanıt veren hesap API'si (ödeme servisi 3 sn sonra 503 döner, askıda
kalmaz) ve ödeme DB bağlantılarının sıfırlanması (aynı `Idempotency-Key` ile tek ödeme). Her senaryodan sonra her
transferin tek ve dengeli kaydı, mizan dengesi ve negatif bakiye olmadığı doğrulanır. Yerelde `make chaos-up` +
`make chaos-network`; CI bu işi her gece ve elle tetiklendiğinde çalıştırır.

**CDC işletimi:** Connect çökerse satırlar PENDING kalır ve mutabakat bunu raporlar; slot WAL'ı tutar (en fazla
2 GB). Relay'lere dönmek için `make cdc-down` (bağlayıcıları durdurur, ofsetleri ve slotları siler).

**`event_sourced_balances` HIGH:** Eksik olgular hâlâ olay günlüğünde veya Kafka'daysa yeniden oynatılır; hiçbir
kaynakta yoksa akış yeniden yazılmaz, `account_streams correct --report <id> --reason "…"` ile gerekçeli bir
`ADJUSTED` olgusu eklenir (önce önizleme, sonra `--apply`).
