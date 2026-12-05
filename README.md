<p align="center">
  <img src="docs/assets/logo.svg" width="88" alt="FinFlow logo">
</p>

<h1 align="center">FinFlow – Distributed Banking &amp; Payment Engine</h1>

> 🇹🇷 Türkçe için: [README.tr.md](README.tr.md)

**FinFlow** is an open-source, production-oriented **simulation** of how a modern bank moves money:
an event-driven microservice platform with a double-entry ledger, idempotent payment APIs, Kafka-based saga
orchestration with compensation, the transactional outbox pattern, hybrid (rules + Isolation Forest) fraud
detection, continuous reconciliation, full observability and a failure-simulation lab.

> ⚠️ **Educational simulation.** FinFlow never processes real money, never connects to real bank accounts and
> uses synthetic data only. It makes no claim of regulatory compliance or PCI DSS certification. The fraud model is
> an educational demonstration, not a validated production fraud detector.

---

## Highlights
| Area | What FinFlow demonstrates |
|---|---|
| **Ledger** | Append-only double-entry journal, DB-enforced balance and immutability triggers, compensating reversals, trial balance |
| **Payments** | Transfers, wallet transfers, simulated deposits/withdrawals, scheduled transfers, cancellation, reversals, refunds, enforced lifecycle state machine |
| **Idempotency** | `Idempotency-Key` scoped per client & operation, fingerprints, `409` on mismatch, concurrency-safe via DB unique keys |
| **Distributed transactions** | Orchestrated sagas over Kafka with persisted state, timeouts, idempotent resends, compensation, stuck detection |
| **Messaging** | Transactional outbox in every service, inbox de-duplication, retry topics with exponential backoff, DLQs, lag monitoring |
| **Consistency** | Row-level locking, CHECK constraints, unique operation ids – concurrency tests prove no double spending |
| **Fraud** | 7 behavioural rules + Isolation Forest trained on synthetic data, risk levels, manual review, optional LLM explanations |
| **Reconciliation** | Periodic checks of ledger vs account balances, pending payments, stuck sagas, outbox backlog, expired reservations |
| **Security** | RS256 JWT + refresh rotation, RBAC (5 roles) + object-level authorization, rate limiting, audit log, masking |
| **Observability** | Structured JSON logs with correlation ids, OpenTelemetry → Jaeger, Prometheus metrics, Grafana dashboard, alert rules |
| **Failure lab** | 11 scripted scenarios (crash, ledger outage, Kafka interruption, duplicates, timeouts, saga failure …) with automatic verification |
| **UI** | React + TypeScript + Tailwind + shadcn/ui dashboard, dark/light mode, **English & Turkish** |

## Architecture
```mermaid
flowchart LR
  U([Customers & staff]) --> FE[Frontend<br/>React + TS]
  FE --> GW[API Gateway<br/>FastAPI]
  GW --> ID[Identity<br/>Django/DRF]
  GW --> AC[Account<br/>Django/DRF]
  GW --> PA[Payment<br/>FastAPI + Celery]
  GW --> OR[Orchestrator<br/>FastAPI]
  GW --> LE[Ledger<br/>FastAPI]
  GW --> FR[Fraud<br/>FastAPI + sklearn]
  GW --> NO[Notification<br/>FastAPI]
  GW --> RE[Reporting<br/>Django/DRF + Celery]
  PA & OR & AC & LE & FR & NO & RE & ID <-->|commands & events<br/>outbox / inbox| K[(Apache Kafka)]
  ID --- D1[(identity db)]
  AC --- D2[(account db)]
  PA --- D3[(payment db)]
  OR --- D4[(orchestrator db)]
  LE --- D5[(ledger db)]
  FR --- D6[(fraud db)]
  NO --- D7[(notification db)]
  RE --- D8[(reporting db)]
```
Each service owns its database (separate PostgreSQL database **and** role); services never touch another
service's data. Details: [ARCHITECTURE.md](ARCHITECTURE.md) · Requirements: [REQUIREMENTS.md](REQUIREMENTS.md) ·
Tasks & decisions: [TASKS.md](TASKS.md).

### Payment sequence
```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant P as Payment
  participant O as Orchestrator
  participant A as Account
  participant F as Fraud
  participant L as Ledger
  C->>P: POST /payments/transfers + Idempotency-Key
  P->>P: tx{idempotency row, payment CREATED, outbox}
  P-->>C: 202 Accepted (poll GET /payments/{id})
  P--)O: payment.requested
  O--)A: account.validate_payment → account.validated
  O--)F: fraud.evaluate_payment → fraud.checked
  O--)A: account.reserve_funds → funds.reserved
  O--)L: ledger.post_entry → ledger.posted (atomic, balanced)
  O--)A: account.capture_funds → funds.captured
  O--)P: payment.transition_status(COMPLETED)
```

### Saga & compensation
```mermaid
stateDiagram-v2
  [*] --> Validate
  Validate --> FraudCheck: account.validated
  Validate --> Failed: validation_failed
  FraudCheck --> Reserve: APPROVE
  FraudCheck --> AwaitingReview: REVIEW
  AwaitingReview --> Reserve: analyst APPROVE
  AwaitingReview --> Failed: analyst REJECT
  FraudCheck --> Failed: REJECT
  Reserve --> PostLedger: funds.reserved
  Reserve --> Failed: reservation_failed
  PostLedger --> Capture: ledger.posted
  PostLedger --> Release: posting_failed
  Capture --> Completed: funds.captured
  Capture --> PostReversal: capture_failed
  PostReversal --> Release: reversal posted
  Release --> Failed: funds.released
  Completed --> [*]
  Failed --> [*]
```

### Data model (simplified)
```mermaid
erDiagram
  ACCOUNT ||--o{ FUNDS_RESERVATION : reserves
  ACCOUNT ||--o{ BALANCE_MOVEMENT : records
  PAYMENT ||--o{ PAYMENT_STATUS_HISTORY : tracks
  SAGA ||--o{ SAGA_STEP : logs
  JOURNAL_ENTRY ||--|{ JOURNAL_LINE : "balanced lines"
  LEDGER_ACCOUNT ||--o{ JOURNAL_LINE : posts
  JOURNAL_ENTRY |o--o| JOURNAL_ENTRY : reverses
  FRAUD_ASSESSMENT ||--o| FRAUD_ALERT : raises
```

## Product tour
Recorded against the running `docker compose` stack with the seeded synthetic data.

<table>
<tr><td width="50%"><img src="docs/gifs/01-login-dashboard.gif" alt="One-click demo sign-in (admin pre-filled) → platform overview"><br><sub>One-click demo sign-in (admin pre-filled) → platform overview</sub></td><td width="50%"><img src="docs/gifs/02-transfer-flow.gif" alt="Customer transfer: idempotent submit → live lifecycle until COMPLETED"><br><sub>Customer transfer: idempotent submit → live lifecycle until COMPLETED</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/03-payment-lifecycle.gif" alt="Payment lifecycle: state machine path, reversal and saga swim-lanes"><br><sub>Payment lifecycle: state machine path, reversal and saga swim-lanes</sub></td><td width="50%"><img src="docs/gifs/04-ledger-explorer.gif" alt="Double-entry ledger explorer with live trial balance"><br><sub>Double-entry ledger explorer with live trial balance</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/05-fraud-review.gif" alt="Fraud monitoring → manual review with explainable rule hits"><br><sub>Fraud monitoring → manual review with explainable rule hits</sub></td><td width="50%"><img src="docs/gifs/06-service-health.gif" alt="Service health: circuit breakers, outbox backlog, consumer lag"><br><sub>Service health: circuit breakers, outbox backlog, consumer lag</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/07-kafka-events.gif" alt="Kafka event explorer incl. DLQ topics and raw envelopes"><br><sub>Kafka event explorer incl. DLQ topics and raw envelopes</sub></td><td width="50%"><img src="docs/gifs/08-failure-simulation.gif" alt="Failure lab: duplicate request after timeout → verified, no double charge (2× speed)"><br><sub>Failure lab: duplicate request after timeout → verified, no double charge (2× speed)</sub></td></tr>
<tr><td width="50%"><img src="docs/gifs/09-reconciliation.gif" alt="Reconciliation: accounts vs. ledger vs. payments vs. sagas"><br><sub>Reconciliation: accounts vs. ledger vs. payments vs. sagas</sub></td><td width="50%"><img src="docs/gifs/10-turkish-dark-mode.gif" alt="Full Turkish UI and dark mode"><br><sub>Full Turkish UI and dark mode</sub></td></tr>
</table>

## Verification status (2026-12-05)
| Check | Result |
|---|---|
| Python test suites (10 suites, real PostgreSQL) | ~2,200 tests passing |
| Frontend (lint, 95 unit tests, production build) | passing |
| `docker compose up --build` from an empty state | all services healthy in < 2 min, demo data seeded |
| End-to-end invariant checks (`make e2e`) | 30/30 |
| Failure scenarios (`scripts/run_simulations.py`) | 11/11 |
| Load tests | see [docs/benchmarks.md](docs/benchmarks.md) (100 users: 0 % errors, p95 16 ms) |

## Quick start
Requirements: Docker with ~8 GB RAM for containers.
```bash
cp .env.example .env          # optional – defaults work for a local demo
docker compose up --build
```
| URL | What |
|---|---|
| http://localhost:5173 | Dashboard (EN/TR) |
| http://localhost:8800/api/v1/docs | Aggregated OpenAPI (Swagger UI) |
| http://localhost:13000 | Grafana (admin / `GRAFANA_ADMIN_PASSWORD`) |
| http://localhost:16686 | Jaeger traces |
| http://localhost:19090 | Prometheus |

The login page opens **pre-filled with the demo admin** (`admin@finflow.local`) – just press *Sign in*, or pick
another demo role with one click (set `FRONTEND_DEMO_LOGIN=false` to disable).
Demo logins (password = `DEMO_USER_PASSWORD`, default `Demo!Pass2026`):
customers `alice@`, `bob@`, `carol@`, `deniz@`, `emre@finflow.local`; staff `admin@`, `operator@`, `analyst@`,
`auditor@finflow.local`. The `seed` container creates synthetic customers, accounts, payments and fraud scenarios
through the public API.

Host ports were chosen to avoid clashes with other local stacks: gateway 8800, services 8801–8808, PostgreSQL
15432, Redis 16379, Kafka 19094.

## Demo walkthrough
1. Log in as **alice** → dashboard shows balances, recent payments and metrics from the reporting service.
2. **Money Transfer** → send 25.00 USD to Bob's account number. The form shows its `Idempotency-Key`; the details
   page polls the status and draws the **lifecycle** (state path + saga swim-lanes per service).
3. Log in as **analyst** → *Fraud Monitoring* lists Carol's unusually large transfer; open it in *Manual Review*,
   read the rule hits (EN/TR), optionally generate an AI explanation, approve or reject – the parked saga resumes.
4. Log in as **operator** → reverse a completed payment; the ledger explorer shows the original `PAY-` entry and
   the compensating `REV-` entry; balances are restored.
5. Log in as **admin** → *Failure Simulation* → run `duplicate-request-timeout`, `concurrent-withdrawals`,
   `saga-failure`, `kafka-interruption` … Each run prints a bilingual step log and an automatic verification
   (exactly-once transfer, balanced ledger, no negative balances).
6. *Reconciliation* → run now; *Kafka Event Explorer* → filter by a payment's correlation id to see every command
   and event of its saga; *Service Health* → health, outbox backlog and consumer lag.

## API
Versioned REST under `/api/v1`, OpenAPI per service aggregated by the gateway. Contract with request/response
examples and the standard error format: [docs/api.md](docs/api.md). Example:
```bash
curl -X POST http://localhost:8800/api/v1/payments/transfers \
  -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: 6f1c2b7e-rent-2026-12" -H "Content-Type: application/json" \
  -d '{"source_account_id":"…","destination_account_id":"…","amount":"200.00","currency":"USD"}'
# 202 {"id":"…","status":"CREATED",…}; repeating the call returns the same payment with Idempotent-Replayed: true
```

## Kafka events
40 versioned event/command types on 35 topics, each with `event_id`, `event_type`, `schema_version`,
`occurred_at`, `correlation_id`, `causation_id`, `producer`, `key`, `payload`. Generated reference:
[docs/events.md](docs/events.md). Ordering is guaranteed only per partition key (`payment_id`); consumers are
idempotent; failures go to `retry.<group>` (exponential backoff) and then `dlq.<group>`.

## Financial consistency guarantees
See [docs/failure-recovery.md](docs/failure-recovery.md) and the ADRs:
* Σ debits = Σ credits for every entry and globally (DB trigger + reconciliation).
* Journal entries are immutable; reversals are compensating entries.
* Repeated requests/messages cannot create duplicate movements (idempotency keys, unique references and operation ids, inbox).
* Balances cannot go negative through concurrency (row locks + CHECK constraints) – proven by concurrency tests.
* Every completed transfer references a valid ledger posting (verified by reconciliation).

## Architecture Decision Records
[docs/adr/](docs/adr/README.md): Kafka · double-entry · transactional outbox · idempotency · Redis is not the source
of truth · saga orchestration · consistency boundaries · double-spending prevention.

## Security
See [SECURITY.md](SECURITY.md): RS256 JWT with refresh rotation, five roles with object-level authorization,
rate limiting, audit trail, masking, env-based secrets, NetworkPolicies, non-root containers.

## Testing
| Suite | Command |
|---|---|
| All Python services (real PostgreSQL) | `make test` |
| One service | `make test-ledger` |
| Frontend (lint, unit, build) | `make frontend-test` |
| End-to-end invariants against the running stack | `make e2e` |
| Load tests (Locust) | `make load-100`, `make load-500`, `make load-1000` |

Coverage includes unit, integration, API, saga compensation, outbox, duplicate events, idempotency, concurrency /
double-spending, Hypothesis property tests for the ledger, fraud, authorization and recovery tests.

## Performance
Methodology and measured results: [docs/benchmarks.md](docs/benchmarks.md). Numbers are only published when
they were actually measured on the documented hardware.

## Repository layout
```
libs/finflow-common   shared library: money, event contracts, Kafka runtime, outbox/inbox, auth, observability, chaos
services/             gateway, identity, account, payment, orchestrator, ledger, fraud, notification, reporting
frontend/             React dashboard
infra/                postgres init, prometheus, grafana, otel collector, kubernetes (kustomize)
loadtest/             Locust scenarios, monitor, results
docs/                 api, events, adr, failure recovery, benchmarks, conventions
scripts/              seed, end-to-end checks, k8s generator
```

## Roadmap
- [ ] Multi-currency transfers with FX quotes and FX revaluation entries
- [ ] Kafka transactions for read-process-write consumers; schema registry (Avro/Protobuf)
- [ ] Per-tenant partitioning and sharded ledgers
- [ ] mTLS service mesh, Vault-based secrets, OIDC login
- [ ] Event-sourced read models with snapshotting; CDC (Debezium) as an alternative outbox relay
- [ ] Chaos experiments with real network faults (Toxiproxy) in CI
- [ ] Helm chart and Strimzi/CloudNativePG production profile

## Contributing & license
See [CONTRIBUTING.md](CONTRIBUTING.md). Released under the [MIT License](LICENSE).
