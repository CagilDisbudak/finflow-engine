# Performance Benchmarks / Performans Ölçümleri

> Only measured numbers are published here; nothing is extrapolated. All runs: 2026-12-05.
> Burada yalnızca gerçekten ölçülmüş sonuçlar yer alır; hiçbir değer tahmin edilmemiştir.

## Environment / Ortam
* Single Apple-silicon laptop (12 cores, 32 GB RAM). Docker VM: 12 vCPU / 7.7 GB, **shared with another unrelated
  ~20-container stack** that was running at the same time.
* Full FinFlow stack via `docker compose up` (≈ 30 containers, one replica of every API and worker), Locust load
  generator on the same machine – it competes for CPU with the system under test, so these are lower bounds.
* Load profile: gateway rate limiting and identity auth throttling disabled (`make load-prepare`), trace sampling
  5 % (`OTEL_SAMPLE_RATIO=0.05`), fraud decision forced to APPROVE during the run so that **every transfer exercises
  the full saga** (validate → fraud → reserve → ledger post → capture → complete). Without that, synthetic users
  firing a transfer every few seconds are – correctly – rejected by the velocity rule (≈ 80 % of payments in a first
  exploratory run).
* Each virtual user: registers a synthetic customer, opens 2 accounts, makes a simulated deposit, then mixes balance
  queries (weight 5), payment history (3), transfers (2), status polling (2) and duplicate retries with the same
  `Idempotency-Key` (1) with 0.5–2 s think time. Throughput at 100 users is therefore client-paced.
* Commands: `make load-prepare && loadtest/run.sh <users> <spawn-rate> <duration>`; summary:
  `.venv/bin/python loadtest/summarize.py`. Raw CSV/HTML: `loadtest/results/`.

## Results / Sonuçlar

| Users | Duration | Requests | Error rate | Req/s | Avg | P95 | P99 | Payments accepted/s | Completed TPS¹ | Saga end-to-end p50 / p95 | DB connections max (avg) | Max Kafka lag² |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 100 | 3 min | 15,475 | **0.00 %** | 86.1 | 12 ms | 16 ms | 35 ms | 18.4 | **16.15** | 1.8 s / 2.2 s | 38 (34) | 7,838 |
| 500 (before relay fix) | 3 min | 65,817 | 0.50 % | 366.1 | 209 ms | 600 ms | 5,200 ms | 77.8 | 5.13 | 190 s / 539 s | 54 (45) | 133,354 |
| **500 (after relay fix)** | 3 min | 69,304 | **0.00 %** | 385.2 | 139 ms | 440 ms | **970 ms** | 82.1 | 6.10 | 157 s / 205 s | 60 (41) | 188,319 |
| 1000 (before relay fix) | 5 min | 77,392 | 5.32 % | 258.2 | 1,150 ms | 6,000 ms | 26,000 ms | 46.4 | –³ | –³ | 63 (46) | 231,902 |

¹ Payments created **and** completed inside the measurement window, divided by its length.
² Sum over all consumer groups; dominated by the reporting projection, which ingests every topic.
³ The 1000-user run started while the 500-user backlog was still settling; none of its payments completed inside the
window (they completed afterwards).

Per endpoint, 100 / 500 users (P50 / P95 / P99 ms): balance 6/9/13 → 17/890/5,900 · payment list 9/15/19 →
30/330/2,400 · transfer 11/19/29 → 37/360/2,700 · duplicate retry (idempotent replay) 5/9/13 → 18/230/1,700
(before the fix; see `loadtest/results/summary.md` for every endpoint and run).

## Correctness under load / Yük altında doğruluk
Checked directly in the databases after the runs (and the backlog had drained):
* idempotency keys mapped to more than one payment: **0** (out of ~36,000 payments);
* payments without an idempotency record: **0**;
* duplicate retries that returned a different payment: **0** (Locust flags this as a `CORRECTNESS` failure;
  all reported failures were 503/504 overload responses);
* after the clean 500-user run, once the backlog had drained (0 running sagas): unbalanced journal entries **0**,
  duplicate ledger references **0**, Σ debits = Σ credits in every currency (USD 5,053,387.50 = 5,053,387.50),
  completed payments without a ledger entry **0 / 3,666**, account (available + reserved) vs ledger balance
  mismatches **0** across all accounts, negative balances **0**, dangling reservations **0**.
* Note: the forced fraud APPROVE is lifted when Locust stops, so payments still queued at that moment were evaluated
  normally afterwards – 9,657 were rejected by the velocity rule and 1,334 failed with `INSUFFICIENT_FUNDS` (their
  user's funding deposit was itself still queued). Both are correct outcomes, not errors.

## Bottlenecks found and fixed / Bulunan ve giderilen darboğazlar
1. **Outbox relay (fixed).** At 500+ users the orchestrator's outbox reached **104,459** unpublished rows: the relay
   marked every published row with its own `UPDATE`. Fix: one bulk `UPDATE … WHERE id = ANY(…)` per batch and batches
   of 500 (`finflow_common/outbox`). After the fix the backlog drained at ≈ 600 messages/s (≈ 60–70 sagas/s with no
   concurrent API load) and the 500-user run had 0 % errors and a 5× lower P99.
2. **Saga resend amplification (fixed).** With a 15 s step timeout the orchestrator re-sent 27,528 commands during
   the backlog (all replies were correctly ignored, no saga became STUCK). Default timeout raised to 45 s
   (Kafka retry topics already absorb short outages).
3. **Synchronous offset commits (fixed).** Consumers now commit asynchronously after the handler's DB commit
   (still at-least-once) with a final synchronous commit on shutdown.
4. **Trace store memory (fixed).** Jaeger's in-memory store reached ~700 MB with 100 % sampling and was restarted,
   briefly stalling the shared VM. Capped (`MEMORY_MAX_TRACES`, 768 MB limit) and sampling made configurable.
5. **Settlement pipeline throughput (addressed 2026-12-06, see the next section).** With one worker per service and
   single-threaded handlers, completed transfers plateau at ≈ 16/s while the API accepts 80+/s, so a backlog forms
   and saga latency grows to minutes. Money stays safe (accepted payments are idempotent and complete later).
   Next steps: more worker replicas per consumer group (topics have 6 partitions; scaling fraud/reporting workers
   was demonstrated to drain lag), batching inside handlers, avoiding double envelope validation in the relay, and a
   partial index on `outbox_messages(id) WHERE status='PENDING'`.
   → Worker replicas are now supported and measured below (+68 % completed TPS); envelope validation is done once.
6. **Password hashing during registration.** PBKDF2 with 1,000,000 iterations costs ~0.5 s CPU per registration;
   bursts of hundreds of registrations dominate the P99 at 500–1000 users. This is intentional security cost.
7. **1,000 users** saturate this shared machine: 5.3 % errors (gateway 503/504 from circuit breakers and timeouts).

## Settlement pipeline scaling (2026-12-06) / Ödeme hattı ölçekleme
**Method.** `loadtest/pipeline_bench.py` isolates the asynchronous pipeline: 20 funded synthetic customers fire
**3,000 transfers as fast as the API accepts them** (≈ 290–330 accepted/s), fraud forced to APPROVE so every
transfer runs the full saga, then the payment database is polled until all are terminal. Kafka consumer lag per
group and container CPU are sampled every ~10 s. Raw JSON: `loadtest/results/pipeline/`.
**Environment.** Same laptop, Docker VM 12 vCPU / 7.7 GB, **no other stack running** (yesterday's runs shared the VM
with an unrelated ~20-container stack, and Locust ran on the same machine). Rate limits off, 5 % trace sampling.

| Worker replicas (fraud / orchestrator / account / payment) | Workers | Completed TPS¹ | Peak 10-s TPS | Saga latency p50 / p95² | All 3,000 completed |
|---|---|---|---|---|---|
| 1 / 1 / 1 / 1 | 8 | **39.6** | 94 | 52 s / 66 s | ✅ |
| 2 / 2 / 1 / 1 | 10 | **56.6** (+43 %) | 162 | 40 s / 44 s | ✅ |
| 3 / 3 / 2 / 2 | 14 | **66.4** (+68 %) | 162 | 31 s / 36 s | ✅ |
| 3 / 3 / 2 / 2, final relay (hold-back) | 14 | **62.0** | – | 34 s / 38 s | ✅ (0 ordering retries, e2e 29/30³) |

¹ completed transfers ÷ (last completion − first creation). Run-to-run variance at the same configuration was
≈ ±5 TPS (two other 1-replica runs: 37.7 and 48.5). ² For a burst of 3,000 transfers accepted within ~10 s, so this
is mostly queueing time, not per-payment processing time (an idle pipeline completes a transfer in ~2–3 s).
³ The one failing end-to-end check is reconciliation correctly reporting 30 orchestrator outbox rows that became
`FAILED` while Kafka was being OOM-killed (see below); their 28 sagas had all completed through resends.

**Why one replica plateaus.** Average handler time per transfer (Prometheus): fraud ≈ 19 ms (evaluation 9.5 ms +
~5 status-change projections) and orchestrator ≈ 24 ms (7 replies × ~3.4 ms) → ≈ 40–50 transfers/s per
single-threaded worker, exactly the measured ceiling.

**What had to be fixed before replicas helped** (the first scaled attempt was *slower*, 30.7 TPS):
1. **Partition assignment.** `cooperative-sticky` balances only the total partition count, so a second payment
   worker received no `payment.commands` partition at all. Consumers now use `range` (configurable via
   `KAFKA_PARTITION_ASSIGNMENT`), which splits every topic evenly (6 partitions / 3 replicas = 2 each).
2. **Publish order with several relays.** `SKIP LOCKED` let two relay replicas publish different batches at once,
   so `PROCESSING` could reach the payment service before `FUNDS_RESERVED` ("Invalid transition" retries). The relay
   now takes a per-service transaction-scoped advisory lock: one relay publishes at a time, any replica takes over.
3. **Order after a broker outage.** A row in retry backoff no longer gets overtaken by later rows of the same key.
4. **A relay that cannot reach Kafka backs off** (2 s … 30 s) instead of grabbing the lock every 250 ms.
5. **Kafka healthcheck** no longer starts a ~250 MB JVM every 10 s (plain TCP check), and Postgres
   `max_wal_size` is 4 GB (20 of 63 checkpoints had been forced by WAL volume); durability settings unchanged.
6. **Reconciliation false positives.** The ledger balance list reports only `total`, so reconciliation read only
   the first 100 ledger accounts and flagged every other account as a mismatch once there were >100 accounts.
   A direct database comparison showed **0 mismatches across all 432 accounts**; the pager now derives the page count.

**Memory is the practical limit on this machine.** Each extra worker needs ~150 MB. With the other stack running
(VM ≈ 300 MB free) even two extra replicas made the kernel OOM-kill Kafka (16 restarts, no clean shutdown) and a
Postgres backend; those runs were discarded. Nothing was lost: afterwards every saga was terminal, the trial
balance was balanced and account vs. ledger balances matched.

**Next bottleneck.** With 14 workers Postgres CPU rose from 110 % to 183 % while per-worker CPU fell, i.e. the single
PostgreSQL instance that hosts all eight service databases is becoming the shared limit. Next steps: handler
batching (several messages per transaction), batching the reporting projection (it lags by 65–98 k messages under a
burst, outside the critical path), and separate database instances per service in a production profile.

## Handler batching (2026-12-06) – not measured yet / henüz ölçülmedi
The reporting projection – the largest consumer (every topic, up to ~1,560 msg/s and 65–98 k messages behind
during a burst) – now handles up to 200 events per database transaction (`REPORTING_CONSUMER_BATCH_SIZE`), turning
up to 200 commits into one. Correctness is covered by unit tests and a real-broker test; the throughput effect has
**not** been measured yet (the machine was shared with other stacks). To measure: run `make pipeline-bench` once
with `REPORTING_CONSUMER_BATCH_SIZE=1` and once with the default and compare completed TPS, reporting lag and
Postgres CPU. No number is published until then.

## Türkçe özet
Tek bir dizüstü bilgisayarda (Docker VM başka bir yığınla paylaşımlı) 100 kullanıcıda %0 hata, p95 16 ms ve saniyede
16 tamamlanan transfer ölçüldü. 500 kullanıcıda outbox relay darboğazı bulundu ve giderildi: hata oranı %0,5'ten
%0'a, p99 5,2 sn'den 0,97 sn'ye indi. API katmanı saniyede 80+ ödemeyi kabul edebiliyor; asenkron uzlaşma hattı ise
eşzamanlı yük altında saniyede ~16 transferde doyuyordu. 2026-12-06'da worker kopyaları desteklendi: yalnızca ödeme
hattını ölçen testte (3.000 transfer) tamamlanan transfer hızı 1 kopyada 39,6/sn, fraud ve orchestrator ×2'de
56,6/sn, ×3 (account ve payment ×2) ile 66,4/sn oldu (+%68). Bunun için partition ataması `range` yapıldı, outbox
relay'leri advisory lock ile tek aktif hale getirildi (sıra korunur) ve mutabakatın 100'den fazla hesapta yanlış
uyuşmazlık bildirmesine yol açan sayfalama hatası düzeltildi. Sıradaki darboğaz, tüm servis veritabanlarını
barındıran tek PostgreSQL örneği. Para güvenliği yük altında da
korundu: aynı anahtara birden fazla ödeme 0, dengesiz yevmiye kaydı 0. 1000 kullanıcı bu makineyi doyuruyor (%5,3 hata).
