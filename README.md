<p align="center">
  <img src="docs/assets/logo.svg" width="88" alt="FinFlow logo">
</p>

<h1 align="center">FinFlow – Distributed Banking &amp; Payment Engine</h1>

<p align="center">
  <b>See how a modern bank really moves money – sagas, Kafka, a double-entry ledger and fraud scoring, all visible in one dashboard.</b><br>
  🇹🇷 <a href="README.tr.md">Türkçe README</a>
</p>

<p align="center">
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-0c1311">
  <img alt="Python 3.12" src="https://img.shields.io/badge/python-3.12-0c1311">
  <img alt="Django + FastAPI" src="https://img.shields.io/badge/Django%20%2B%20FastAPI-microservices-0c1311">
  <img alt="Apache Kafka" src="https://img.shields.io/badge/Apache%20Kafka-sagas%20%2B%20outbox-0c1311">
  <img alt="React + TypeScript" src="https://img.shields.io/badge/React%20%2B%20TypeScript-dashboard-10b981">
  <img alt="EN / TR" src="https://img.shields.io/badge/UI-English%20%7C%20T%C3%BCrk%C3%A7e-10b981">
</p>

<p align="center">
  <img src="docs/gifs/01-login-dashboard.gif" width="100%" alt="FinFlow: one-click demo sign-in and the live platform overview">
</p>

> ⚠️ **Educational simulation.** FinFlow never processes real money, never connects to real bank accounts and uses
> synthetic data only. It makes no claim of regulatory compliance or PCI DSS certification. The fraud model is an
> educational demonstration, not a validated production fraud detector.

---

## Contents
1. [What is FinFlow?](#what-is-finflow)
2. [Quick start (2 minutes)](#quick-start)
3. [Product tour – every screen explained](#product-tour)
4. [Architecture](#architecture)
5. [Core concepts in plain language](#core-concepts-in-plain-language)
6. [Financial consistency guarantees](#financial-consistency-guarantees)
7. [API, events and security](#api-events-and-security)
8. [Testing, verification and performance](#testing-verification-and-performance)
9. [Repository layout, roadmap, contributing](#repository-layout)

---

## What is FinFlow?
When you press **Send** in a banking app, a lot happens before the money arrives: the request must not be executed
twice, the accounts are validated, a fraud engine scores the payment, the money is reserved, the books are updated
with a balanced double-entry posting, and if *anything* fails half-way the system must undo the earlier steps.
Real banks do this across many independent services that talk through messages.

**FinFlow rebuilds that machinery end-to-end and makes every step visible.** It is an open-source,
production-oriented simulation with nine Python microservices, Apache Kafka, PostgreSQL, Redis, Celery and a
React dashboard – built so you can *watch* distributed-systems patterns work, break them on purpose in a failure
lab, and verify that no money is ever lost or created.

| Area | What FinFlow demonstrates |
|---|---|
| **Ledger** | Append-only double-entry journal, DB-enforced balance and immutability triggers, compensating reversals, trial balance |
| **Payments** | Transfers, wallet transfers, simulated deposits/withdrawals, scheduled transfers, cancellation, reversals, refunds, an enforced lifecycle state machine |
| **Multi-currency** | Cross-currency transfers with single-use FX quotes (spread, 60 s price guarantee), entries balanced per currency through FX position accounts, spread revenue, periodic FX revaluation into unrealised P&L |
| **Idempotency** | `Idempotency-Key` scoped per client & operation, request fingerprints, `409` on mismatch, concurrency-safe via DB unique keys |
| **Distributed transactions** | Orchestrated sagas over Kafka with persisted state, timeouts, idempotent resends, compensation, stuck-saga detection |
| **Messaging** | Transactional outbox in every service, Kafka transactions (atomic outbox batches, retry/DLQ moves committed with their offset), inbox de-duplication, retry topics with exponential backoff, dead-letter queues, schema registry with compatibility gates, lag monitoring |
| **Consistency** | Row-level locking, CHECK constraints, unique operation ids – concurrency tests prove there is no double spending |
| **Fraud** | 7 behavioural rules + an Isolation Forest trained on synthetic data, risk levels, manual review, optional LLM explanations |
| **Reconciliation** | 8 periodic checks: ledger vs. account balances, event-sourced model vs. account service, pending payments, stuck sagas, outbox backlog, expired reservations … |
| **Security** | RS256 JWT + refresh rotation, OIDC single sign-on (Authorization Code + PKCE; Dex locally), secrets from Vault with per-service policies and rotation, service-to-service mTLS (Linkerd) on Kubernetes, RBAC (5 roles) + object-level authorization, rate limiting, audit log, data masking |
| **Observability** | Structured JSON logs with correlation ids, OpenTelemetry → Jaeger, Prometheus metrics, Grafana dashboard, alert rules |
| **Failure lab** | 11 scripted scenarios (crash, ledger outage, Kafka interruption, duplicates, timeouts, saga failure …) with automatic verification |
| **UI** | React + TypeScript + Tailwind + shadcn/ui, light & dark mode, fully **English & Turkish** |

---

## Quick start
**Requirements:** Docker with ~8 GB of memory for containers. Nothing else – no local Python or Node needed.
```bash
git clone <this-repo> finflow-engine && cd finflow-engine
cp .env.example .env          # optional – the defaults work for a local demo
docker compose up --build     # first build takes a few minutes; afterwards < 2 min to healthy
```
A one-shot `seed` container then creates synthetic customers, accounts, payments and fraud cases **through the public
API**, so the dashboard is full of data the first time you open it.

| URL | What you get |
|---|---|
| **http://localhost:5173** | The FinFlow dashboard (English / Turkish, light / dark) |
| http://localhost:8800/api/v1/docs | Aggregated OpenAPI / Swagger UI for all services |
| http://localhost:13000 | Grafana (user `admin`, password = `GRAFANA_ADMIN_PASSWORD`, default `finflow-grafana-local`) |
| http://localhost:16686 | Jaeger distributed traces |
| http://localhost:19090 | Prometheus |

### Demo accounts
The login page opens **pre-filled with the demo admin** – just press **Sign in**. Use the chips above the form to
switch to another role with one click. All demo users share the password `DEMO_USER_PASSWORD` (default
`Demo!Pass2026`). Set `FRONTEND_DEMO_LOGIN=false` to start with an empty form.

| Role | E-mail | What this role can do |
|---|---|---|
| **Admin** | `admin@finflow.local` | Everything: failure lab, settings, user roles, reconciliation review, reversals |
| **Operator** | `operator@finflow.local` | Read any account, freeze / close accounts, reverse payments, event explorer, service health |
| **Fraud analyst** | `analyst@finflow.local` | Fraud monitoring and manual review (approve / reject parked payments) |
| **Auditor** | `auditor@finflow.local` | Read-only access to everything, including the audit log |
| **Customer** | `alice@`, `bob@`, `carol@`, `deniz@`, `emre@finflow.local` | Own accounts, wallets, transfers, refunds, notifications |

Host ports were chosen to avoid clashes with other local stacks: gateway 8800, services 8801–8808, frontend 5173,
PostgreSQL 15432, Redis 16379, Kafka 19094, schema registry 18081, Dex (SSO) 15556, Grafana 13000. SSO demo users
(password `Demo!Pass2026`): `sso.customer@`, `sso.admin@`, `alice@finflow.local` – *Sign in with Dex* on the login page.

---

## Product tour
Every GIF below was recorded against the running `docker compose` stack with the seeded synthetic data – nothing
is mocked. Each section explains **what you see**, **what happens behind the scenes** and **how to try it yourself**.

### 1. One-click sign-in and the platform overview
<img src="docs/gifs/01-login-dashboard.gif" width="100%" alt="Demo sign-in and platform overview">

**What you see:** the login form is already filled with the demo admin; *Sign in with Dex* below it is single
sign-on through OpenID Connect (ADR-0012). After signing in, the *Money in motion*
map shows how many payments in the selected window were initiated, flagged by fraud, are in flight at the account
service and were settled in the ledger, plus the failed / compensated branch. Below it: total volume per
currency, success rate, average end-to-end latency, throughput and Kafka lag.

**Behind the scenes:** login goes through the API gateway to the identity service, which issues an RS256 JWT
(15-minute access token, rotating 7-day refresh token). Every dashboard number comes from the **reporting
service**, which builds its own read model by consuming the Kafka events of all other services – it never reads
another service's database.

**Try it:** switch the time window (1 h / 24 h / 7 days / 30 days) or click a stage of the map to jump to the
matching list.

### 2. Accounts and wallets
<img src="docs/gifs/11-accounts-wallets.gif" width="100%" alt="Accounts list, account detail and wallets">

**What you see:** a customer's checking, savings and wallet accounts with *available*, *reserved* and *total*
balances. *Open account* asks for the **entity** – the legal entity of the group that keeps the account's books
(ADR-0015). The account detail shows the **ledger balance** next to the operational balance, every balance
movement and the **event-sourced balance**, folded from the account's event stream, with time travel (ADR-0010).
*Wallets* offers instant wallet-to-wallet transfers by account number.

**Behind the scenes:** the account service owns operational balances and **reservations** (money held for
in-flight payments). The ledger service is the financial source of truth; the reconciliation job continuously
checks that both agree. Opening an account publishes `account.created`, which the ledger and payment services use
to build their own projections.

**Try it:** sign in as `alice`, open *Accounts* → an account → *Balance movements*.

### 3. Sending money – an idempotent transfer, live
<img src="docs/gifs/02-transfer-flow.gif" width="100%" alt="Customer transfer until COMPLETED">

**What you see:** Alice moves 125.00 USD from her main account to savings. The form shows the generated
**Idempotency-Key**; after submitting, the payment page updates live through `CREATED → VALIDATING → FRAUD_CHECK →
FUNDS_RESERVED → PROCESSING → COMPLETED`, with the status timeline and the lifecycle diagram.

**Behind the scenes:**
1. The payment service stores the idempotency record, the payment and an outbox message in **one database
   transaction** and answers `202 Accepted` immediately.
2. The outbox relay publishes `payment.requested` to Kafka; the **orchestrator** starts a saga.
3. The saga sends commands and waits for replies: validate accounts → fraud check → reserve funds → post a
   balanced ledger entry → capture funds → mark the payment completed → notify.
4. Pressing *Send* twice (or a network retry) returns the **same** payment with `Idempotent-Replayed: true` –
   money never moves twice.

**Try it:** submit the same transfer twice quickly, or call the API with the same `Idempotency-Key` and a
different amount → `409 IDEMPOTENCY_KEY_REUSED`.

### 3b. Cross-currency transfer with a live FX quote
<img src="docs/gifs/21-fx-transfer.gif" width="100%" alt="Cross-currency transfer with an FX quote">

**What you see:** Alice pays Emre's EUR account from her USD account. As soon as the destination's currency
differs, the form asks the payment service for a **quote**: client rate, what the beneficiary receives, the mid
rate, the spread and how long the price is held (60 s, then *Refresh quote*). The completed payment shows the
received amount and the rate.

**Behind the scenes:** the quote is stored and **single-use** – the transfer must carry its `fx_quote_id`, the
same amount and currencies, and it must not be expired (`FX_QUOTE_REQUIRED / INVALID / EXPIRED`). The saga
reserves the USD amount, posts one journal entry that balances **in each currency** – USD: customer ↔
`SYSTEM:FX:USD`; EUR: `SYSTEM:FX:EUR` at the mid rate ↔ customer + `SYSTEM:FX_REVENUE:EUR` (the spread) – and
the capture credits the converted EUR amount. A reversal gives back exactly the original amounts in both
currencies; refunds of FX transfers are refused.

<img src="docs/gifs/22-fx-revaluation.gif" width="100%" alt="FX rate change and revaluation">

**FX revaluation:** in *Admin settings → FX rates* an admin moves the EUR rate and runs a revaluation. The
bank's FX positions are valued in USD at the new rates and the change is booked as unrealised P&L
(`SYSTEM:FX_REVAL:USD` ↔ `SYSTEM:FX_PNL:USD`); runs are append-only and also happen every 15 minutes.

### 4. Payment lifecycle and saga swim-lanes
<img src="docs/gifs/03-payment-lifecycle.gif" width="100%" alt="Lifecycle state machine and saga swim-lanes">

**What you see:** the full payment state machine with the path this payment actually took highlighted, the
possible transitions it did not take (cancel, fail, reverse), and **saga swim-lanes**: one lane per service, one
block per command / reply, with timings.

**Behind the scenes:** illegal transitions are rejected by the payment service (e.g. `COMPLETED → PROCESSING` is
impossible). The orchestrator persists every saga step, so after a crash it resumes exactly where it stopped;
replies are matched by `(saga_id, step)` and duplicates are ignored.

**Try it:** *Payment lifecycle* → pick a recent payment, or open any payment and press *Lifecycle view*.

### 5. Transaction history with filters and export
<img src="docs/gifs/12-transaction-history.gif" width="100%" alt="Transaction history filters and CSV/PDF export">

**What you see:** every payment, filterable by status, type, account and date range, sortable, and exportable as
**CSV or PDF**.

**Behind the scenes:** lists come from the payment service with server-side pagination; exports are produced by
the reporting service (Celery). Customers only ever see their own payments – object-level authorization returns
`404` for anything else, so the existence of other customers' data does not leak.

### 6. Reversals and refunds – compensating, never editing
<img src="docs/gifs/13-reversal.gif" width="100%" alt="Operator reverses a completed payment">

**What you see:** an operator reverses a completed 42.00 USD transfer and gives a reason. The status moves to
`REVERSING` and then `REVERSED`; the ledger section now shows the original `PAY-` entry **and** a compensating
`REV-` entry.

**Behind the scenes:** ledger entries are **immutable** (database triggers block `UPDATE` / `DELETE`). A reversal
never edits history – it posts a new, opposite entry linked by `reverses_entry_id` (unique, so a payment can only
be reversed once). Refunds are separate `REFUND` payments, bounded by the remaining refundable amount.

**Try it:** sign in as `operator`, open a completed payment → *Reverse*. As the recipient of a payment, use
*Refund* for a partial refund; asking for more than what is left returns `422`.

### 7. Double-entry ledger explorer
<img src="docs/gifs/04-ledger-explorer.gif" width="100%" alt="Ledger explorer with live trial balance">

**What you see:** the immutable journal (each entry expands into its debit and credit lines), the ledger accounts,
and a live **trial balance** per currency showing Σ debits = Σ credits.

**Behind the scenes:** a deferred constraint trigger refuses to commit any entry whose debits and credits differ;
`UNIQUE(reference)` makes posting idempotent. Customer accounts are credit-normal liabilities of the bank;
`SYSTEM:CASH` accounts are debit-normal assets – the same model real banks use.

**Sharded books (ADR-0015):** every account belongs to a legal entity of the group (`finflow`, `acme`), and each
entity's books live in their own ledger database. A transfer between entities is posted as one part per shard, each
balanced on its own and linked by mirrored `SYSTEM:INTERSHARD` clearing accounts – the explorer shows a shard badge
per entry and the per-shard / clearing status under the trial balance.

### 8. Fraud monitoring and manual review
<img src="docs/gifs/05-fraud-review.gif" width="100%" alt="Fraud monitoring and manual review">

**What you see:** risk distribution, decisions, open alerts and the anomaly model version. A fraud analyst opens
an alert: a 0–100 risk score, every **rule hit** with its contribution (in English and Turkish), the Isolation
Forest anomaly score and a structured explanation – then **approves** or **rejects**.

**Behind the scenes:** 7 behavioural rules (`LARGE_AMOUNT`, `VELOCITY`, `UNUSUAL_FREQUENCY`, `NEW_ACCOUNT`,
`NEW_BENEFICIARY`, `REPEATED_FAILURES`, `SPENDING_PATTERN_CHANGE`) are combined with an Isolation Forest trained on
synthetic data. `REVIEW` decisions **park** the saga in `AWAITING_REVIEW`; the analyst's decision is published as
`fraud.reviewed` and the saga resumes or fails. An optional LLM can describe the case, but it never influences
scores, decisions or balances.

**Try it:** sign in as `analyst` → *Fraud monitoring* → an alert with status *Open*.

### 9. Reconciliation
<img src="docs/gifs/09-reconciliation.gif" width="100%" alt="Running a reconciliation report">

**What you see:** reconciliation reports with duration, status and how many of the **8 checks** passed; each
report lists its discrepancies with severity, expected vs. actual values, and can be acknowledged or resolved.

**Behind the scenes:** the checks are `trial_balance`, `account_vs_ledger`, `completed_without_ledger`,
`pending_payments`, `stuck_sagas`, `outbox_backlog`, `expired_reservations` and `event_sourced_balances` (the
event-sourced account model must equal the account service). Discrepancies are **reported, never
auto-corrected** – fixing money silently is exactly what a bank must not do.

**Try it:** *Reconciliation* → *Run now* (it also runs automatically every 5 minutes).

### 10. Kafka event explorer
<img src="docs/gifs/07-kafka-events.gif" width="100%" alt="Kafka event explorer with DLQ topics">

**What you see:** every command and event projected by the reporting service, with topic, partition, offset,
producer and key; retry and **dead-letter** topics are listed first. Filtering by `payment.completed` and opening a
row shows the raw versioned envelope and the **registered schema** it was published with (ADR-0009).

**Behind the scenes:** 40 versioned event / command types on 35 topics. Every envelope carries `event_id`,
`schema_version`, `correlation_id` and `causation_id`, so a whole saga can be followed by one correlation id.
Failed messages go to `retry.<group>` with exponential backoff and finally to `dlq.<group>`.

**Try it:** copy a payment's correlation id into the *Correlation ID* filter to see its complete conversation.

### 11. Service health
<img src="docs/gifs/06-service-health.gif" width="100%" alt="Service health with circuit breakers and outbox">

**What you see:** each service with latency and **circuit-breaker** state, Redis and Kafka health, the
transactional-outbox backlog per service and Kafka consumer lag per group.

**Behind the scenes:** the gateway probes `/health/ready` of every service; services expose Prometheus metrics on
`/metrics`; consumer lag comes from `kafka-exporter`. The page auto-refreshes every 10 seconds.

### 12. Failure simulation lab
<img src="docs/gifs/08-failure-simulation.gif" width="100%" alt="Failure lab: duplicate request after timeout">

**What you see:** 11 scenarios, each with a bilingual explanation. Running *Duplicate request after timeout* prints
a live step log and finishes with an automatic **verification**: exactly one transfer was executed, the ledger is
balanced, no balance went negative. (GIF at 2× speed.)

**Behind the scenes:** faults are injected through Redis keys (`chaos:<service>:<fault>`) that the services check
at runtime – delays, crashes, unavailability, duplicate publishing, delayed delivery. Available scenarios:
`duplicate-request-timeout`, `payment-service-crash`, `ledger-outage`, `kafka-interruption`, `duplicate-events`,
`delayed-delivery`, `fraud-rejection`, `concurrent-withdrawals`, `saga-failure`, `notification-failure`,
`network-timeout`.

**Try it:** sign in as `admin` → *Failure simulation* → *Run scenario*. You can also set individual faults with a
TTL in *Active faults*.

### 13. Notifications and the audit log
<img src="docs/gifs/15-notifications-audit.gif" width="100%" alt="Notifications and audit log">

**What you see:** the customer's bell and notification centre (in-app and simulated e-mail, read / unread), then an
auditor browsing the **audit log**: who did what, on which resource, from which IP, with which outcome.

**Behind the scenes:** the notification service reacts to payment events. Security-relevant actions in every
service (logins, refreshes, transfers, reversals, role changes, fault injections …) are published as
`audit.recorded` and stored centrally; sensitive values are masked.

### 14. Admin settings
<img src="docs/gifs/16-admin-settings.gif" width="100%" alt="Admin settings: users, roles and fraud thresholds">

**What you see:** user and role management (create staff users, change roles, deactivate accounts) and the fraud
thresholds (medium / high / critical score, large-amount limit, velocity window, LLM explanations on / off).

**Behind the scenes:** only `ADMIN` may change roles or settings, and an admin cannot change their own account.
Threshold changes take effect for the next assessment and are audited.

### 15. Command palette, Turkish UI and dark mode
<img src="docs/gifs/14-command-palette.gif" width="100%" alt="Command palette">
<img src="docs/gifs/10-turkish-dark-mode.gif" width="100%" alt="Turkish UI and dark mode">

**What you see:** <kbd>⌘</kbd>/<kbd>Ctrl</kbd> + <kbd>K</kbd> jumps to any page or action (switch theme, switch
language, sign out). Every text in the interface exists in **English and Turkish**; the theme follows the system
or can be fixed to light / dark.

### 16. Self-registration
<img src="docs/gifs/17-register.gif" width="100%" alt="Registering a new customer">

**What you see:** a new customer registers with a live password-policy checklist and lands on their own empty
dashboard. Self-registration always creates a `CUSTOMER`; staff accounts are created by an administrator.

### 17. Observability – Grafana, Jaeger and the API docs
<img src="docs/gifs/18-grafana.gif" width="100%" alt="Grafana platform dashboard">

**Grafana** (http://localhost:13000): the provisioned *FinFlow – Platform Overview* dashboard – request rate,
error rate, latency percentiles, Kafka consumer lag, outbox backlog, saga outcomes and circuit-breaker state,
fed by Prometheus.

<img src="docs/gifs/19-jaeger-trace.gif" width="100%" alt="Jaeger trace waterfall">

**Jaeger** (http://localhost:16686): OpenTelemetry traces of HTTP calls – here a request through the gateway into
a backend service, with every span and its timing. The asynchronous Kafka steps of a saga are tied together by
their `correlation_id`, which you can follow in the Kafka event explorer.

<img src="docs/gifs/20-api-docs.gif" width="100%" alt="Aggregated Swagger UI">

**API docs** (http://localhost:8800/api/v1/docs): the gateway aggregates the OpenAPI documents of all nine services
into a single Swagger UI with request and response schemas.

---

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
Each service owns its database (a separate PostgreSQL database **and** role); no service ever reads another
service's data – they cooperate only through Kafka messages and a few authenticated internal HTTP calls.

| Service | Technology | Responsibility |
|---|---|---|
| API Gateway | FastAPI | Routing, JWT pre-validation, rate limiting, circuit breakers, health, failure-lab API |
| Identity | Django + DRF | Registration, login, JWT issuing (RS256 + JWKS), roles, audit log, admin settings |
| Account | Django + DRF | Accounts, operational balances, fund reservations (double-spending protection) |
| Payment | FastAPI + Celery | Payment API, idempotency, lifecycle state machine, scheduled transfers |
| Orchestrator | FastAPI | Saga orchestration, timeouts, compensation, recovery |
| Ledger | FastAPI | Double-entry journal – the financial source of truth |
| Fraud | FastAPI + scikit-learn | Rules + Isolation Forest, manual review, explanations |
| Notification | FastAPI | In-app and simulated e-mail notifications |
| Reporting | Django + DRF + Celery | Dashboard metrics, reports, CSV/PDF, reconciliation, Kafka event explorer |

Details: [ARCHITECTURE.md](ARCHITECTURE.md) · Requirements: [REQUIREMENTS.md](REQUIREMENTS.md) ·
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

### Saga and compensation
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

---

## Core concepts in plain language
| Concept | In one sentence | Where to see it |
|---|---|---|
| **Double-entry ledger** | Every movement is recorded twice – a debit and an equal credit – so the books always balance and errors become visible. | Ledger explorer, trial balance |
| **Idempotency key** | A unique key per request lets the server recognise a retry and return the first result instead of moving money again. | Transfer form, failure lab |
| **Saga** | A long business transaction split into steps across services; if a step fails, earlier steps are undone by compensating actions. | Lifecycle view, swim-lanes |
| **Transactional outbox** | The business change and the message announcing it are saved in the same database transaction, so a crash can never lose or invent an event. | Service health (outbox backlog) |
| **Inbox / de-duplication** | Consumers remember processed event ids, so a redelivered message has no effect. | Failure lab: *duplicate-events* |
| **Reservation** | Money is first held, then captured; concurrent payments cannot spend the same balance. | Account detail (reserved), *concurrent-withdrawals* |
| **Reconciliation** | An independent job compares the systems with each other and reports every mismatch. | Reconciliation |
| **Dead-letter queue** | Messages that keep failing are parked for inspection instead of blocking the stream. | Kafka event explorer |

---

## Financial consistency guarantees
See [docs/failure-recovery.md](docs/failure-recovery.md) and the ADRs:
* Σ debits = Σ credits for every entry and globally (database trigger + reconciliation).
* Journal entries are immutable; reversals are compensating entries.
* Repeated requests or messages cannot create duplicate movements (idempotency keys, unique references and operation ids, inbox).
* Balances cannot go negative through concurrency (row locks + CHECK constraints) – proven by concurrency tests.
* Every completed transfer references a valid ledger posting (verified by reconciliation).
* With sharded ledgers every shard balances on its own and inter-entity clearing mirrors (reconciliation, ADR-0015).

**Architecture Decision Records** – [docs/adr/](docs/adr/README.md): Kafka · double-entry · transactional outbox ·
idempotency · Redis is not the source of truth · saga orchestration · consistency boundaries · double-spending
prevention · Kafka transactions + schema registry · CDC + event sourcing · Helm/operators · OIDC · Vault · mTLS ·
tenant ledger shards.

---

## API, events and security
**REST API** – versioned under `/api/v1`, OpenAPI per service aggregated by the gateway. Contract with
request/response examples and the standard error format: [docs/api.md](docs/api.md).
```bash
curl -X POST http://localhost:8800/api/v1/payments/transfers \
  -H "Authorization: Bearer $TOKEN" -H "Idempotency-Key: 6f1c2b7e-rent-2026-12" -H "Content-Type: application/json" \
  -d '{"source_account_id":"…","destination_account_id":"…","amount":"200.00","currency":"USD"}'
# 202 {"id":"…","status":"CREATED",…}; repeating the call returns the same payment with Idempotent-Replayed: true
```
Money is always a decimal **string** in JSON (`"200.00"`); floats are rejected with `400`.

**Kafka events** – 40 versioned event / command types on 35 topics, each with `event_id`, `event_type`,
`schema_version`, `occurred_at`, `correlation_id`, `causation_id`, `producer`, `key`, `payload`. Generated
reference: [docs/events.md](docs/events.md). Ordering is guaranteed per partition key (`payment_id`); consumers are
idempotent; failures go to `retry.<group>` and then `dlq.<group>`. Outbox batches and retry/DLQ moves are Kafka
transactions (consumers read `read_committed`). Every event type is registered in the schema registry
(`http://localhost:18081`, subject `finflow.<event_type>.v<n>`, `BACKWARD_TRANSITIVE`); snapshots live in
[contracts/schemas/](contracts/schemas) and `make schemas-check` / CI reject incompatible changes ([ADR-0009](docs/adr/0009-kafka-transactions-and-schema-registry.md)).

**Security** – [SECURITY.md](SECURITY.md): RS256 JWT with refresh rotation, five roles with object-level
authorization (`404` instead of `403` for other customers' objects), rate limiting, audit trail, masking of
sensitive fields, secrets from the environment, Kubernetes NetworkPolicies, non-root containers.

| Capability | Customer | Operator | Fraud analyst | Auditor | Admin |
|---|---|---|---|---|---|
| Own accounts / payments | ✅ | – | – | – | – |
| Read any account | – | ✅ | ✅ | ✅ | ✅ |
| Reverse payment | – | ✅ | – | – | ✅ |
| Fraud review | – | read | ✅ | read | ✅ |
| Audit log | – | – | – | ✅ | ✅ |
| Event explorer, service health | – | ✅ | – | ✅ | ✅ |
| Failure lab, settings, roles | – | – | – | – | ✅ |

---

## Testing, verification and performance
| Suite | Command |
|---|---|
| All Python services (real PostgreSQL) | `make test` |
| One service | `make test-ledger` |
| Frontend (lint, unit tests, build) | `make frontend-test` |
| End-to-end invariants against the running stack | `make e2e` |
| Real network faults (Toxiproxy: DB latency/outage, hung HTTP dependency, connection resets) | `make chaos-up` then `make chaos-network` |
| Event contracts: snapshots current + compatible with `HEAD` in the schema registry | `make schemas-check` (`make schemas` regenerates) |
| CDC instead of the relays (Debezium): start, verify, switch back | `make cdc-up`, `make cdc-check`, `make cdc-down` |
| Helm chart: lint + every profile against Kubernetes and CNPG/Strimzi schemas | `make helm-check` |
| Single sign-on through the local Dex (real login form, replay, wrong password) | `make sso-check` |
| Secrets from Vault: start, verify isolation, rotate DB passwords, go back | `make vault-up`, `make vault-check`, `make vault-rotate`, `make vault-down` |
| Ledger shards per legal entity: acme account, inter-entity transfer + reversal, reconciliation | `make shard-check` |
| Production profile on kind (CloudNativePG + Strimzi), then e2e through it | `make k8s-kind`, `make k8s-kind-test`, `make k8s-kind-down` |
| Same with the Linkerd mesh, then prove service-to-service mTLS from the proxy metrics | `make k8s-kind-mesh`, `make k8s-kind-mtls` |
| Load tests (Locust) | `make load-100`, `make load-500`, `make load-1000` |

Coverage includes unit, integration, API, saga compensation, outbox, duplicate events, idempotency, concurrency /
double-spending, Hypothesis property tests for the ledger, fraud, authorization and recovery tests.

**Verification status (2026-12-06)**
| Check | Result |
|---|---|
| Python test suites (10 suites, real PostgreSQL + Kafka + schema registry) | ~2,320 tests passing |
| Frontend (lint, 108 unit tests, production build) | passing |
| `docker compose up --build` from an empty state | all services healthy in < 2 min, demo data seeded |
| End-to-end invariant checks (`make e2e`, incl. cross-currency) | 39 / 39 |
| Network chaos through Toxiproxy (`make chaos-network`, nightly in CI) | 14 / 14 |
| CDC publishing through Debezium (`make cdc-check`) + e2e in CDC mode | 20 / 20 + 39 / 39 |
| Two ledger shards (`make shard-check`): inter-entity transfer, reversal, reconciliation BALANCED | 12 / 12 |
| Helm production profile on kind: 8 CloudNativePG clusters + Strimzi Kafka 4.3, e2e through it | 39 / 39 |
| Failure scenarios (`scripts/run_simulations.py`) | 11 / 11 |
| Load tests | see [docs/benchmarks.md](docs/benchmarks.md) (100 users: 0 % errors, p95 16 ms) |
| Settlement pipeline (3,000-transfer burst) | 39.6 completed TPS with 1 worker per service → 66.4 with `make up-scaled` (+68 %) |

Performance numbers are only published when they were actually measured on the documented hardware –
methodology and results in [docs/benchmarks.md](docs/benchmarks.md).

---

## Repository layout
```
libs/finflow-common   shared library: money, event contracts, Kafka runtime, outbox/inbox, auth, observability, chaos
services/             gateway, identity, account, payment, orchestrator, ledger, fraud, notification, reporting
frontend/             React dashboard
infra/                postgres init, prometheus, grafana, otel collector, toxiproxy, schema registry, kubernetes (kustomize)
deploy/helm/finflow   Helm chart: bundled dev profile, CloudNativePG + Strimzi production profile, kind values
contracts/schemas     JSON Schema snapshots of every event (schema registry)
loadtest/             Locust scenarios, monitor, results
docs/                 api, events, adr, failure recovery, benchmarks, conventions, gifs
scripts/              seed, end-to-end checks, failure scenarios, k8s generator
```

## Roadmap
- [x] Multi-currency transfers with FX quotes and FX revaluation entries
- [x] Kafka transactions for read-process-write consumers; schema registry (JSON Schema via Karapace – Avro/Protobuf deliberately not used, see ADR-0009)
- [x] Per-tenant partitioning and sharded ledgers: one ledger shard per legal entity, inter-entity clearing (ADR-0015)
- [x] mTLS service mesh (Linkerd), Vault-based secrets, OIDC login (ADR-0012 – 0014)
- [x] Event-sourced read models with snapshotting; CDC (Debezium) as an alternative outbox relay (ADR-0010)
- [x] Chaos experiments with real network faults (Toxiproxy) in CI
- [x] Helm chart and Strimzi / CloudNativePG production profile, separate PostgreSQL per service (ADR-0011)

## Contributing & license
See [CONTRIBUTING.md](CONTRIBUTING.md). Released under the [MIT License](LICENSE).
