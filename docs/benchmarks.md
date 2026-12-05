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
5. **Still open – settlement pipeline throughput under concurrent load.** With one worker per service and
   single-threaded handlers, completed transfers plateau at ≈ 16/s while the API accepts 80+/s, so a backlog forms
   and saga latency grows to minutes. Money stays safe (accepted payments are idempotent and complete later).
   Next steps: more worker replicas per consumer group (topics have 6 partitions; scaling fraud/reporting workers
   was demonstrated to drain lag), batching inside handlers, avoiding double envelope validation in the relay, and a
   partial index on `outbox_messages(id) WHERE status='PENDING'`.
6. **Password hashing during registration.** PBKDF2 with 1,000,000 iterations costs ~0.5 s CPU per registration;
   bursts of hundreds of registrations dominate the P99 at 500–1000 users. This is intentional security cost.
7. **1,000 users** saturate this shared machine: 5.3 % errors (gateway 503/504 from circuit breakers and timeouts).

## Türkçe özet
Tek bir dizüstü bilgisayarda (Docker VM başka bir yığınla paylaşımlı) 100 kullanıcıda %0 hata, p95 16 ms ve saniyede
16 tamamlanan transfer ölçüldü. 500 kullanıcıda outbox relay darboğazı bulundu ve giderildi: hata oranı %0,5'ten
%0'a, p99 5,2 sn'den 0,97 sn'ye indi. API katmanı saniyede 80+ ödemeyi kabul edebiliyor; asenkron uzlaşma hattı ise
eşzamanlı yük altında saniyede ~16 transferde doyuyor ve bir birikim oluşuyor. Para güvenliği yük altında da
korundu: aynı anahtara birden fazla ödeme 0, dengesiz yevmiye kaydı 0. 1000 kullanıcı bu makineyi doyuruyor (%5,3 hata).
