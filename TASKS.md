# FinFlow – Implementation Tasks / Uygulama Görevleri

Status 2026-12-05: all phases implemented and verified (see README → Verification status).

Legend: `[x]` done and tested · `[~]` implemented, partially verified · `[ ]` not done.
Açıklama: `[x]` tamamlandı ve test edildi · `[~]` uygulandı, kısmen doğrulandı · `[ ]` yapılmadı.

## Phase 0 – Design / Tasarım
- [x] Inspect repository (new, empty) / Depo incelemesi (yeni, boş)
- [x] REQUIREMENTS.md
- [x] ARCHITECTURE.md (service boundaries, schemas, invariants, lifecycle, API, events, consistency)
- [x] TASKS.md

## Phase 1 – Infrastructure & authentication / Altyapı ve kimlik doğrulama
- [x] Shared library `finflow-common` (money, envelope, catalog, kafka runtime, outbox/inbox, auth, errors, logging, tracing, metrics, resilience, chaos) – 43 tests incl. real Kafka + PostgreSQL
- [x] Identity service: register, login, refresh (rotation + blacklist), me, JWKS, roles, lockout
- [x] Gateway: routing, JWT pre-check, rate limiting, correlation IDs, circuit breaker, health aggregation
- [x] Audit log store + API (`audit.recorded` consumer)

## Phase 2 – Accounts & ledger / Hesaplar ve defter
- [x] Account service: CRUD, freeze/unfreeze/close, movements, reservations, capture/release/credit
- [x] Ledger service: ledger accounts, atomic balanced posting, reversal, immutability triggers, trial balance
- [x] Concurrency tests on real PostgreSQL (reservation, posting)
- [x] Property-based tests (Hypothesis) for ledger balancing

## Phase 3 – Payments & idempotency / Ödemeler ve idempotency
- [x] Payment API: transfers, deposits, withdrawals, refunds, scheduled transfers, cancel, reverse
- [x] State machine + history
- [x] Idempotency (DB unique key, fingerprint, 409 on mismatch, concurrent safety, retention job)

## Phase 4 – Kafka & transactional outbox
- [x] Topic catalog + creation script, partition key strategy (`docs/events.md` generated)
- [x] Outbox relay (ordered, retry, backoff), inbox dedupe (shared library, tested on PostgreSQL)
- [x] Retry topic with exponential backoff, DLQ (shared library, tested on real Kafka)

## Phase 5 – Saga orchestration / Saga orkestrasyonu
- [x] Transfer / withdrawal / deposit / refund / reversal sagas
- [x] Timeouts + resend, compensation, STUCK detection, restart recovery
- [x] Cancellation at step boundaries

## Phase 6 – Fraud & reconciliation / Dolandırıcılık ve mutabakat
- [x] Rules engine + Isolation Forest (synthetic data), risk levels, explanations
- [x] Manual review workflow, optional LLM explanations
- [x] Reconciliation checks, reports, discrepancies review, alerts

## Phase 7 – Frontend / Arayüz
- [x] App shell, auth, i18n (EN/TR), dark/light mode
- [x] Customer pages: dashboard, accounts, wallets, transfer, history, details, lifecycle
- [x] Staff pages: ledger explorer, fraud monitoring/review, reconciliation, event explorer, service health, audit logs, admin settings, simulations

## Phase 8 – Observability & failure simulation / Gözlemlenebilirlik ve hata simülasyonu
- [x] Prometheus metrics (18 targets up), Grafana dashboard, OpenTelemetry tracing (9 services in Jaeger)
- [x] Chaos flags + simulation scenarios API + UI

## Phase 9 – Testing & load testing / Test ve yük testi
- [x] Unit, integration, API, E2E, invariant, idempotency, concurrency, saga, outbox, duplicate event, fraud, authorization, recovery tests
- [x] Locust scenarios (100 / 500 / 1000 users) measured – docs/benchmarks.md
- [x] Raise settlement-pipeline throughput: horizontally scalable workers (`*_WORKER_REPLICAS`, `make up-scaled`),
      `range` partition assignment, single-active outbox relay (advisory lock) with per-key order kept after broker
      outages, relay backoff, lighter Kafka healthcheck, WAL tuning – 39.6 → 66.4 completed TPS (+68 %), see
      benchmarks "Settlement pipeline scaling" / ödeme hattı ölçeklendi
- [~] Handler batching: the reporting projection now handles up to 200 events per transaction (savepoint per event,
      offsets after commit; unit + real-broker tests) – **throughput effect not yet measured** (`make pipeline-bench`
      with `REPORTING_CONSUMER_BATCH_SIZE=1` vs `200`) / toplu işleme uygulandı, etkisi henüz ölçülmedi
- [x] Separate PostgreSQL instances per service in a production profile: Helm chart `deploy/helm/finflow`, one
      CloudNativePG cluster per service + Strimzi Kafka (RF 3), validated with kubeconform (CI) and on kind
      (ADR-0011) / servis başına ayrı PostgreSQL
- [x] Multi-currency transfers: single-use FX quotes (payment rate book, spread, 60 s), entries balanced per
      currency through SYSTEM:FX:<CUR>, spread revenue, FX revaluation (ledger, on demand + every 15 min),
      FX-aware account capture, USD-equivalent large-amount fraud rule, UI quote panel and admin FX tab,
      e2e 39/39 / çok para birimli transferler
- [x] Network chaos with Toxiproxy (`docker-compose.chaos.yml`, `scripts/network_chaos.py`): DB latency/outage,
      hung account API, payment DB connection resets – 14 checks, nightly CI job `network-chaos` / gerçek ağ hatalarıyla kaos


- [x] Kafka transactions: atomic relay batches (poison row isolated, collateral retried at once), retry/DLQ moves
      committed with their offset (read-process-write), `read_committed` consumers; schema registry (Karapace,
      JSON Schema, `BACKWARD_TRANSITIVE` + enum rule), `contracts/schemas` snapshots, `schema-init` deploy gate,
      CI job `schema-compat` (ADR-0009) / Kafka transaction'ları ve şema kaydı

- [x] CDC (Debezium 3.4) as alternative outbox publisher: Outbox Event Router per service DB, relay → sweeper
      confirmed by the replication slot, gap-free handover snapshot, `make cdc-up/cdc-check/cdc-down`
      (20 checks, e2e 39/39 in CDC mode, median transfer 0.84 s vs 1.67 s relay) / alternatif outbox yayımlayıcısı
- [x] Event-sourced account read model: permanent account stream, snapshots every 25 events, time travel API +
      UI card, backfill command, reconciliation check `event_sourced_balances` (ADR-0010) / olay kaynaklı model

- [x] OIDC single sign-on: Authorization Code + PKCE in identity (server-side state/nonce/verifier, ID-token
      verification, external identities, role mapping for new users only), Dex in compose, Helm `oidc.*`, UI
      button + callback; 12 unit tests, `make sso-check` 11/11 (ADR-0012) / OIDC tek oturum açma

- [x] Secrets from Vault: per-service KV entry + read-only policy + token, entrypoint hook (compose values blank),
      `make vault-rotate` (8 DB roles + internal token), `vault-down`, External Secrets in the chart; vault-check
      17/17, e2e 39/39 with Vault and after rotation (ADR-0013) / Vault'tan gizli bilgiler

- [x] mTLS with Linkerd: chart `mesh.linkerd`, one ServiceAccount (= mesh identity) per service, jobs unmeshed;
      kind + Linkerd edge-26.12.1: 22 meshed pods, proxy metrics show tls="true" with per-service client ids,
      e2e through the mesh (ADR-0014) / Linkerd ile mTLS

- [x] Per-tenant ledger shards: accounts belong to a legal entity (`tenant`, `TENANTS`, `/accounts/tenants`),
      ledger accounts live in their tenant's shard (`LEDGER_SHARDS`, `TENANT_SHARDS`, directory in shard 0),
      inter-entity entries split per currency group with mirrored `SYSTEM:INTERSHARD` clearing, ordered multi-shard
      commit + idempotent replay, merged reads, per-shard trial balance, reconciliation checks, Helm (one CNPG
      cluster per extra shard), UI shard badge + tenant select; `make shard-check` 12/12, e2e 39/39 (ADR-0015) /
      kiracı bazlı defter parçaları

## Phase 10 – Documentation & GitHub / Dokümantasyon ve GitHub
- [x] README (EN) + README.tr.md, diagrams, demo walkthrough, screenshots
- [x] ADRs 0001–0015 (EN + TR)
- [x] CONTRIBUTING, SECURITY, LICENSE (MIT), roadmap
- [x] GitHub Actions CI, Makefile, `.env.example`, Kubernetes manifests (Kustomize, generated)

## Decision log / Karar günlüğü
| Date | Decision |
|---|---|
| 2026-12-05 | Saga commands and replies travel over Kafka (no synchronous saga RPC) so that every step is recoverable from the outbox. |
| 2026-12-05 | Operational balances + reservations in Account Service, journal in Ledger Service; reconciliation proves equality. |
| 2026-12-05 | One PostgreSQL instance with one database + role per service for local development. |
| 2026-12-05 | Host ports 88xx/15432/16379/19094 chosen to avoid clashes with other local stacks. |
| 2026-12-05 | Saga replies matched by (saga_id, step); timed-out commands re-sent with a new event id and identical payload (outbox rows are unique by event id). |
| 2026-12-05 | Fraud calibration: anomaly weight 40→30, HIGH threshold 60→70 (new-customer signal was double-counted). |
| 2026-12-05 | Load-test fixes: bulk outbox UPDATE + batch 500, async offset commits, saga step timeout 45 s, Jaeger memory cap, configurable trace sampling. |
| 2026-12-05 | `CHAOS_REDIS_URL` wins over service Redis URLs so every service sees gateway-written fault flags. |
| 2026-12-05 | Shared-library fixes found by tests: DRF circular import, `require_roles` under postponed annotations, Decimal→float in FastAPI dict responses, DB clock for outbox backoff. |
| 2026-12-06 | Worker replicas via compose `deploy.replicas`; consumers use the `range` assignor (cooperative-sticky left a hot topic on one replica). |
| 2026-12-06 | Outbox relay is single-active per service (transaction-scoped advisory lock) and holds back later rows of a key whose earlier row is in backoff – per-key order beats parallel publishing; one relay publishes several hundred msg/s. |
| 2026-12-06 | Default replicas stay at 1 (memory: ~150 MB per worker); `make up-scaled` for 3/3/2/2. |
| 2026-12-06 | Batch mode only for the reporting projection; financial consumers keep one transaction per message (short row locks, no cross-batch deadlocks). Offsets: auto-store off, explicit commit after the DB commit, synchronous commit of processed offsets on shutdown, revoked partitions forgotten. |
| 2026-12-06 | FAILED outbox rows are resolved by an operator (`finflow_common.outbox.admin`: requeue or discard with reason, dry run by default) – never automatically. |
| 2026-12-06 | FX: the payment service owns the rate book (DB, admin API); the ledger reads it via the internal API for revaluation (Redis is not a source of truth). Quotes are single-use and expire after 60 s; FX transfers cannot be scheduled or refunded (reversal instead). |
| 2026-12-06 | FX ledger model: one entry, balanced per currency; legs booked against SYSTEM:FX:<CUR> at the mid rate, spread to SYSTEM:FX_REVENUE:<CUR>; revaluation books Δ(USD value of positions) to SYSTEM:FX_REVAL:USD ↔ SYSTEM:FX_PNL:USD. The INV-1 trigger now checks each line against its account's currency. |
| 2026-12-06 | New event fields are optional (schema_version unchanged); single-currency ledger lines keep the old wire format (no `currency` key). |
| 2026-12-06 | Network chaos runs nightly (and on demand), not on every push: it rebuilds the whole stack behind Toxiproxy (~15 min). A hung dependency is a 30 s latency toxic (the 2.12 `timeout` toxic with 0 closes immediately). |
| 2026-12-06 | Kafka transactions for every worker producer; `transactional.id = <client id>-<hostname>` (stable across restarts → fences the predecessor; unique per replica → no fencing ping-pong between relays that alternate on the advisory lock). |
| 2026-12-06 | Schema registry = Karapace (Confluent API, ~220 MB, Python) with JSON Schema instead of Avro/Protobuf: the wire stays JSON, pydantic stays the source of truth. Registered payloads are closed content models; forward compatibility comes from tolerant readers. Karapace 6.2 misses removed enum values → own rule. |
| 2026-12-06 | Consumers commit the end offset at partition EOF: with transactions every batch leaves a commit marker, and committing `offset+1` left a phantom lag of 1 per partition (measured: 6 per topic). Never for paused or rewound partitions. |
| 2026-12-06 | Karapace runs under a watchdog (compose) / liveness probe (k8s): after a broker stall during a heavy rebuild it stayed unready ("Topic does not yet exist", max.poll exceeded) and blocked `docker compose up`. |
| 2026-12-06 | CDC stays an opt-in override; the relay remains the default (no logical replication, no ~700 MB JVM, no slot to operate). The sweeper derives PUBLISHED from the slot's confirmed LSN, so backlog/reconciliation need no CDC-specific code. Debezium's poll.interval.ms 500 → 50 (6.1 s → 0.84 s per transfer). |
| 2026-12-06 | Event-sourced model in reporting with its own permanent store (the event log is purged after 14 days); balances are sums → order-independent fold; snapshots are only used for `as of t` when all their events happened before t. |
| 2026-12-06 | Account-stream facts are identified by business operation (`op:<operation_id>`), not event id: re-sent saga commands make the idempotent account service re-emit replies with new event ids (reconciliation found 120 accounts double-counted). Lost history (no events 2026-12-06 08:16–08:48, Kafka topics recreated) is corrected by an operator-appended `ADJUSTED` fact with a reason – never by rewriting the stream; the 40 corrections net to 0.00. |
| 2026-12-06 | Helm chart with `bundled` (compose-like) and `operators` profiles; production = one CloudNativePG cluster per service (own server, connection budget, WAL, failover, backups) + Strimzi KRaft Kafka RF 3 / min ISR 2. KafkaTopic resources are generated from the event catalog (drift-tested). Strimzi 1.x forces kafka.strimzi.io/v1 and Kafka 4.x in that profile. |
| 2026-12-06 | Consumers subscribe only after all their topics exist (`consumer_waiting_for_topics`, give up after 10 min → loop restart): on kind four workers that started before Strimzi created the topics never joined their groups until restarted. KafkaTopic resource names replace `_` with `-` (RFC 1123), real name in `spec.topicName`. |
| 2026-12-06 | Vault secrets are loaded by the entrypoints (shell export), not by the applications: no code change per framework, and `docker inspect` shows blank values. Rotation = ALTER ROLE + Vault write + recreate; dev-mode Vault only for the demo. |
| 2026-12-06 | Tenants = legal entities of the group, not customers: an entity's books form a complete ledger, so the shard boundary matches the accounting boundary and only inter-entity transfers cross shards. Shard 0 keeps outbox/inbox, FX runs and the directory. |
| 2026-12-06 | No 2PC across ledger shards: deterministic split + `UNIQUE(reference)` per shard + ordered commit (secondaries first, shard 0 with inbox and reply last) → redelivery completes a half-committed entry; reconciliation flags unbalanced shards and unmirrored clearing. Kafka keys stay `payment_id` (no tenant partitioning: hot partitions, split payment ordering). |
