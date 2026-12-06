# FinFlow – Architecture / Mimari

> This document is the **binding contract** between services. Event payload schemas are defined in code
> (`libs/finflow-common/finflow_common/events/schemas.py`) and rendered to `docs/events.md`.
> Bu belge servisler arasındaki **bağlayıcı sözleşmedir**. Türkçe özet en sondadır.

---

## 1. Context

```mermaid
flowchart LR
  user([Customer / Operator / Analyst / Auditor / Admin]) --> fe[Frontend Dashboard<br/>React + TS]
  fe --> gw[API Gateway<br/>FastAPI]
  gw --> idn[Identity Service<br/>Django + DRF]
  gw --> acc[Account Service<br/>Django + DRF]
  gw --> pay[Payment Service<br/>FastAPI]
  gw --> orc[Transaction Orchestrator<br/>FastAPI]
  gw --> led[Ledger Service<br/>FastAPI]
  gw --> frd[Fraud Service<br/>FastAPI + scikit-learn]
  gw --> ntf[Notification Service<br/>FastAPI]
  gw --> rep[Reporting Service<br/>Django + DRF + Celery]
  subgraph Kafka[Apache Kafka]
    t1[(commands)]
    t2[(domain events)]
    t3[(retry / dlq)]
  end
  idn & acc & pay & orc & led & frd & ntf & rep <--> Kafka
  idn --- pg1[(identity db)]
  acc --- pg2[(account db)]
  pay --- pg3[(payment db)]
  orc --- pg4[(orchestrator db)]
  led --- pg5[(ledger db)]
  frd --- pg6[(fraud db)]
  ntf --- pg7[(notification db)]
  rep --- pg8[(reporting db)]
  gw & pay & rep --- redis[(Redis)]
```

All databases live in one PostgreSQL **instance** for local convenience, but each service has its
**own database and its own role**; a service role has no privileges on any other database.
No service ever reads or writes another service's database.

## 2. Services and ownership

| Service | Tech | Port | Owns (data) | Responsibilities |
|---|---|---|---|---|
| `gateway` | FastAPI + httpx | 8800 | – (Redis: rate limits, simulation runs) | Routing, JWT pre-verification, rate limiting, correlation IDs, circuit breakers, aggregated health & OpenAPI, failure-simulation API |
| `identity` | Django + DRF + SimpleJWT | 8801 | users, customer profiles, refresh-token blacklist, audit log store, admin settings | Registration, login, refresh, roles, JWKS, user admin, audit log API (consumes `audit.recorded`) |
| `account` | Django + DRF | 8802 | accounts, funds reservations, balance movements | Account lifecycle, operational balances, reservations/capture (double-spend guard) |
| `payment` | FastAPI + SQLAlchemy + Celery | 8803 | payments, status history, idempotency keys, account directory projection | Public payment API, idempotency, lifecycle state machine, scheduled transfers |
| `orchestrator` | FastAPI + SQLAlchemy | 8804 | sagas, saga steps | Saga orchestration, timeouts, compensation, recovery |
| `ledger` | FastAPI + SQLAlchemy | 8805 | ledger accounts, journal entries, journal lines | Double-entry source of truth, reversals, trial balance |
| `fraud` | FastAPI + scikit-learn | 8806 | assessments, alerts, behavioural projections, model registry, fraud settings | Rules + Isolation Forest, manual review, explanations |
| `notification` | FastAPI | 8807 | notifications | In-app + simulated e-mail notifications |
| `reporting` | Django + DRF + Celery | 8808 | read models, event log, reconciliation reports, discrepancies | Reports, CSV/PDF export, dashboard metrics, reconciliation, Kafka event explorer |
| `frontend` | React + Vite | 5173 | – | Dashboard UI (EN/TR) |

Every Python service also has a **worker** process (same image, different command) that runs its Kafka
consumers and its outbox relay. `payment` and `reporting` additionally run a Celery worker with beat.
Workers scale horizontally (`<SERVICE>_WORKER_REPLICAS`, up to the 6 partitions per topic): consumers use the
`range` assignor so every topic is split evenly across replicas, and only one replica's outbox relay publishes at
a time (transaction-scoped advisory lock) so per-key order is preserved.

### 2.1 Why balances live in two places
* **Ledger Service** = financial source of truth (journal). A posting and all its lines are committed
  atomically in the ledger database only.
* **Account Service** = operational balances (`available_balance`, `reserved_balance`) needed for
  low-latency authorization and fund *reservation*. It is the double-spend guard.
* Reconciliation proves `account.available + account.reserved == ledger balance` for every account
  (allowing a configurable in-flight window for running sagas). Discrepancies are reported, never
  auto-corrected.

## 3. Money rules
* Amounts are `Decimal` in Python, `NUMERIC(20,4)` in PostgreSQL, and **strings** in JSON (`"200.00"`).
* JSON numbers for amounts are rejected (prevents float parsing). `finflow_common.money.parse_amount`
  is the only accepted parser.
* Supported currencies: `USD`, `EUR`, `GBP`, `TRY` (2 minor digits). Amounts must be `> 0` and have at
  most 2 decimals. Maximum single amount: `1,000,000,000.00`.
* Cross-currency transfers need a single-use **FX quote** (`POST /payments/fx/quotes`, valid 60 s). The client
  rate is the cross mid rate minus a spread (default 50 bp); the beneficiary gets `amount × rate` rounded **down**
  to the minor unit. Rates are synthetic (`finflow_common.fx`), owned by the payment service's rate book.
* A cross-currency journal entry balances **in every currency**: the source leg against `SYSTEM:FX:<SRC>`, the
  destination leg against `SYSTEM:FX:<DST>` at the mid rate, the spread credited to `SYSTEM:FX_REVENUE:<DST>`.
  Every line is in the currency of its own ledger account (DB trigger).
* FX revaluation (ledger, on demand and every 15 min) values the FX positions in USD at current rates and books
  the change as unrealised P&L: `SYSTEM:FX_REVAL:USD` ↔ `SYSTEM:FX_PNL:USD`. Customer balances never change.
* Scheduled FX transfers and refunds of FX transfers are rejected (quotes expire; an operator reversal returns
  exactly the original amounts in both currencies).

## 4. Financial invariants (must always hold)
| ID | Invariant | Enforced by |
|---|---|---|
| INV-1 | For every journal entry, Σ debits = Σ credits per currency | Ledger service validation + deferred constraint trigger |
| INV-2 | Globally Σ debits = Σ credits per currency (trial balance) | Follows from INV-1; verified by reconciliation |
| INV-3 | Journal entries and lines are never updated or deleted | `BEFORE UPDATE OR DELETE` triggers raising exceptions |
| INV-4 | A financial reference is posted at most once | `UNIQUE(reference)` |
| INV-5 | An entry is reversed at most once | `UNIQUE(reverses_entry_id)` |
| INV-6 | `available_balance >= -overdraft_limit`, `reserved_balance >= 0` | CHECK constraints + `SELECT … FOR UPDATE` |
| INV-7 | A reservation (`operation_id`) is created once and moves RESERVED → (RELEASED \| CAPTURED) once | `UNIQUE(operation_id)` + conditional update |
| INV-8 | One idempotency key per (client, operation) | `UNIQUE(client_id, operation, key)` |
| INV-9 | One saga per (payment_id, saga_type) | `UNIQUE(payment_id, saga_type)` |
| INV-10 | An event is applied at most once per consumer | `UNIQUE(consumer, event_id)` in `processed_events` |
| INV-11 | Every `COMPLETED` payment references a posted ledger entry | Orchestrator only completes after `ledger.posted`; reconciliation verifies |
| INV-12 | Ledger balance of a non-negative ledger account never < 0 | Row lock + check in posting transaction |
| INV-13 | Σ refunds of a payment ≤ original amount | Row lock on original payment |
| INV-14 | With ledger shards: every shard balances on its own, and clearing `SYSTEM:INTERSHARD:<peer>:<CUR>` of a shard pair mirrors (sum 0) | Deterministic split + per-shard INV-1 trigger; reconciliation (`ledger_shard`, `intershard_clearing`) – ADR-0015 |

## 5. Payment lifecycle

```mermaid
stateDiagram-v2
  [*] --> CREATED
  CREATED --> VALIDATING
  CREATED --> CANCELLED
  VALIDATING --> FRAUD_CHECK
  VALIDATING --> FAILED
  VALIDATING --> CANCELLED
  FRAUD_CHECK --> FUNDS_RESERVED
  FRAUD_CHECK --> PROCESSING: DEPOSIT only
  FRAUD_CHECK --> FAILED
  FRAUD_CHECK --> CANCELLED
  FUNDS_RESERVED --> PROCESSING
  FUNDS_RESERVED --> FAILED
  FUNDS_RESERVED --> CANCELLED
  PROCESSING --> COMPLETED
  PROCESSING --> FAILED
  COMPLETED --> REVERSING
  REVERSING --> REVERSED
  REVERSING --> COMPLETED: reversal failed
  FAILED --> [*]
  CANCELLED --> [*]
  REVERSED --> [*]
```

* The transition table lives in `payment_service/domain/state_machine.py` and is the only way to change
  a status. Every change appends a row to `payment_status_history` (from, to, reason, actor, saga step,
  timestamp) in the same transaction and writes `payment.status_changed` (+ a specific lifecycle event)
  to the outbox.
* Re-applying a transition to the current status is a no-op (idempotent). Out-of-order commands raise a
  retryable error.
* **Cancellation**: `CREATED` (e.g. scheduled, saga not started) → cancelled directly. `VALIDATING`,
  `FRAUD_CHECK`, `FUNDS_RESERVED` → `cancellation_requested=true`, event `payment.cancellation_requested`,
  orchestrator cancels at the next step boundary and releases reservations. `PROCESSING` and later →
  `409 PAYMENT_NOT_CANCELLABLE`.

## 6. Saga orchestration

### 6.1 Transfer (also wallet transfer and refund)

```mermaid
sequenceDiagram
  autonumber
  participant C as Client
  participant P as Payment
  participant O as Orchestrator
  participant A as Account
  participant F as Fraud
  participant L as Ledger
  participant N as Notification
  C->>P: POST /payments/transfers (Idempotency-Key)
  P->>P: tx{ idempotency row, payment CREATED, outbox payment.requested }
  P-->>C: 202 {payment_id, status: CREATED}
  P--)O: payment.requested
  O->>O: tx{ saga RUNNING, outbox payment.transition_status(VALIDATING), account.validate_payment }
  O--)A: account.validate_payment
  A--)O: account.validated
  O--)P: transition FRAUD_CHECK
  O--)F: fraud.evaluate_payment
  F--)O: fraud.checked (APPROVE | REVIEW | REJECT)
  O--)A: account.reserve_funds
  A--)O: funds.reserved
  O--)P: transition FUNDS_RESERVED, then PROCESSING
  O--)L: ledger.post_entry (reference = payment_id)
  L--)O: ledger.posted
  O--)A: account.capture_funds
  A--)O: funds.captured
  O--)P: transition COMPLETED (ledger_reference)
  O--)N: notification.requested
  C->>P: GET /payments/{id} (polling)
```

| # | Step | Command → topic | Success reply | Failure reply | Compensation on later failure |
|---|---|---|---|---|---|
| 1 | `VALIDATE_ACCOUNTS` | `account.validate_payment` → `account.commands` | `account.validated` | `account.validation_failed` | – |
| 2 | `FRAUD_CHECK` | `fraud.evaluate_payment` → `fraud.commands` | `fraud.checked` (APPROVE) | `fraud.checked` (REJECT) | – |
| 2b | `AWAITING_REVIEW` | – (parked) | `fraud.reviewed` (APPROVE) | `fraud.reviewed` (REJECT) | – |
| 3 | `RESERVE_FUNDS` | `account.reserve_funds` → `account.commands` | `funds.reserved` | `funds.reservation_failed` | `account.release_funds` |
| 4 | `POST_LEDGER` | `ledger.post_entry` → `ledger.commands` | `ledger.posted` | `ledger.posting_failed` | `ledger.post_reversal` |
| 5 | `CAPTURE_FUNDS` | `account.capture_funds` → `account.commands` | `funds.captured` | `funds.capture_failed` | – (triggers 4 + 3 compensation) |
| 6 | `COMPLETE` | `payment.transition_status(COMPLETED)` + `notification.requested` | – | – | – |

Saga types and their steps:

| Saga type | Steps |
|---|---|
| `TRANSFER` (incl. `WALLET_TRANSFER`, `REFUND`) | 1, 2, 3, 4 (src → dst), 5 (capture into dst), 6 |
| `WITHDRAWAL` | 1, 2, 3, 4 (src → `SYSTEM:CASH:<CUR>`), 5 (capture, no destination), 6 |
| `DEPOSIT` | 1, 2, 4 (`SYSTEM:CASH:<CUR>` → dst), `CREDIT_FUNDS` (`account.credit_funds` → `funds.credited`), 6 |
| `REVERSAL` (of a COMPLETED payment) | reserve on the original *destination* (if any) → `ledger.post_reversal` → capture into original *source* / credit source (withdrawal) → payment `REVERSED`. Failure → release + payment back to `COMPLETED` with reason. |

Operation ids (reservation/capture keys) are `"<payment_id>"` for the forward flow and
`"<payment_id>:reversal"` for reversals. Ledger references are `"PAY-<payment_id>"` and
`"REV-<payment_id>"`.

### 6.2 Reliability rules
* Saga state + next command are written in **one** orchestrator transaction (outbox).
* Each command carries `command_id` (= envelope `event_id`); a reply's `causation_id` = `command_id`.
  Every reply payload carries `saga_id` and `step`; the orchestrator accepts a reply only if its
  `step` equals the saga's `current_step` (and the saga is in a state that expects it). Late, duplicated
  or replayed replies for an earlier step are ignored and recorded as `IGNORED` in the step log.
* **Timeouts**: if no reply arrives before `next_retry_at`, the recovery loop re-publishes the command
  with an **identical payload and a new `event_id`** (outbox rows are unique by `event_id`). Participants
  are idempotent by natural key (`operation_id`, `reference`, `payment_id`) and re-emit their original
  outcome.
  Backoff: `min(SAGA_STEP_TIMEOUT_SECONDS (45 s in compose/k8s) · 2^attempt, 120 s)` + jitter. Short outages are absorbed by Kafka retry topics; resends are the safety net for lost or dead-lettered work. A too-short timeout causes resend amplification under backlog (measured in load tests, see docs/benchmarks.md); after `SAGA_MAX_ATTEMPTS` (default 8) → `STUCK`
  (reported by reconciliation, visible in UI). A timeout **never** implies failure for the ledger step.
* Fraud `REVIEW` parks the saga in `AWAITING_REVIEW` (no timeout); analyst decision resumes it.
* If a compensation itself cannot complete (e.g. a reversal entry was posted but the follow-up capture fails),
  the saga becomes `STUCK` for human review instead of guessing; it resumes automatically if a late valid reply
  arrives, or an admin retries it.
* Cancellation requests are honoured at step boundaries before `POST_LEDGER`.

## 7. Messaging

### 7.1 Envelope (JSON value of every Kafka message)
```json
{
  "event_id": "8f0e1a1e-…",
  "event_type": "funds.reserved",
  "schema_version": 1,
  "occurred_at": "2026-12-05T13:00:00.123456Z",
  "correlation_id": "c0ffee00-…",
  "causation_id": "1d2c…",
  "producer": "account-service",
  "key": "<partition key>",
  "payload": { }
}
```
Kafka headers mirror `event_type`, `schema_version`, `correlation_id`, plus W3C `traceparent` and – when the schema
registry is configured – `schema_subject` / `schema_id`. Every event type is registered in the schema registry
(Karapace, Confluent API) as JSON Schema subject `finflow.<event_type>.v<schema_version>` with `BACKWARD_TRANSITIVE`
compatibility; reviewed snapshots live in `contracts/schemas/` and CI rejects incompatible changes (ADR-0009).

### 7.2 Topics, keys and consumer groups
| Topic | Producer | Key | Consumer groups |
|---|---|---|---|
| `customer.registered` | identity | customer_id | fraud, reporting |
| `account.created` | account | account_id | ledger, payment, fraud, reporting |
| `account.status_changed` | account | account_id | payment, reporting |
| `payment.requested` | payment | payment_id | orchestrator, fraud, reporting |
| `payment.reversal_requested` | payment | payment_id | orchestrator, reporting |
| `payment.cancellation_requested` | payment | payment_id | orchestrator, reporting |
| `payment.status_changed` | payment | payment_id | fraud, reporting |
| `payment.validated` `payment.rejected` `payment.completed` `payment.failed` `payment.cancelled` `payment.reversed` | payment | payment_id | reporting |
| `account.commands` | orchestrator | payment_id | account |
| `ledger.commands` | orchestrator | payment_id | ledger |
| `fraud.commands` | orchestrator | payment_id | fraud |
| `payment.commands` | orchestrator | payment_id | payment |
| `account.validated` `account.validation_failed` `funds.reserved` `funds.reservation_failed` `funds.released` `funds.captured` `funds.capture_failed` `funds.credited` `funds.credit_failed` | account | payment_id | orchestrator, reporting |
| `ledger.posted` `ledger.posting_failed` | ledger | payment_id | orchestrator, reporting |
| `fraud.checked` `fraud.reviewed` | fraud | payment_id | orchestrator, reporting |
| `saga.state_changed` | orchestrator | payment_id | reporting |
| `notification.requested` | orchestrator | customer_id | notification |
| `notification.sent` | notification | customer_id | reporting |
| `audit.recorded` | all | resource id | identity, reporting |
| `reconciliation.completed` | reporting | report_id | reporting |
| `retry.<group>` / `dlq.<group>` | consumer runtime | original key | same group / operators |

* All payment-related messages are keyed by `payment_id` → strict ordering per payment within a topic.
  There is **no** ordering across topics or keys; handlers must tolerate it (e.g. state machine
  rejects out-of-order transitions with a retryable error).
* Consumer groups are named `<service>-service` (e.g. `orchestrator-service`).

### 7.3 Delivery semantics
* Producers: `acks=all`, `enable.idempotence=true`, and **transactional** in every worker (`KAFKA_TRANSACTIONS`,
  `transactional.id = <client id>-<hostname>`). The outbox relay publishes rows in id order, one Kafka transaction
  per batch, and marks them published only after the commit; consumers read `read_committed`, so a batch is
  visible completely or not at all. If one message fails the transaction is aborted: only that row backs off,
  the others are retried at once, later rows of its key wait (preserves order).
  With several worker replicas only one relay publishes at a time (`pg_try_advisory_xact_lock` per service),
  so batches never overlap and a later event of a payment cannot overtake an earlier one; a replica whose
  broker connection fails backs off so a healthy replica takes over.
* Batch mode (reporting projection only, `CONSUMER_BATCH_SIZE`, default 200): up to N messages are handled in one
  outer transaction where every handler's own block is a savepoint – one commit for N events, a failing event
  rolls back only its savepoint and goes to the retry topic, offsets are committed after the batch commit.
  Financial consumers (account, ledger, payment, orchestrator) keep one transaction per message so that row locks
  are held as briefly as possible.
* Consumers: manual commit **after** the handler's DB transaction commits → at-least-once delivery.
* Idempotent consumers: each handler runs `INSERT INTO processed_events(consumer, event_id) … ON
  CONFLICT DO NOTHING` inside its business transaction; duplicates are skipped and acknowledged.
* Read-process-write: in single-message mode the move to `retry.<group>` / `dlq.<group>` and the consumed offset are
  committed in one transaction (`send_offsets_to_transaction`) – a crash can neither lose the message nor forward
  it twice. Batch mode forwards without offsets (a batch's offsets move only after its DB commit).
* Offsets are not contiguous (each transaction leaves a commit marker); at partition EOF consumers commit the end
  offset, so lag returns to 0 at rest – never past a partition that is paused or was rewound after a failure.
* Alternative publisher (ADR-0010, `docker-compose.cdc.yml`): Debezium reads the outbox INSERTs from the WAL and
  its Outbox Event Router publishes them; `OUTBOX_PUBLISHER=cdc` turns the relay into a sweeper that marks rows
  `PUBLISHED` once the replication slot confirmed them. Per-key order = WAL commit order.
* Failures: `RetryableError` / unexpected errors → `retry.<group>` with headers `x-original-topic`,
  `x-attempt`, `x-not-before` (exponential backoff 1s, 2s, 4s, 8s, 16s + jitter); after
  `KAFKA_MAX_RETRIES` (5) → `dlq.<group>`. `NonRetryableError` or schema-invalid messages → DLQ directly.
* **At-least-once ≠ exactly-once business effects**: the broker may redeliver after a crash between the
  DB commit and the offset commit, the relay may publish a row twice if it crashes after the broker ack
  but before marking it published, and retries re-deliver. Exactly-once *business* execution is obtained
  only by idempotent handlers (inbox table + natural unique keys such as `reference`, `operation_id`).

## 8. Consistency boundaries
| Operation | Consistency | Mechanism |
|---|---|---|
| Ledger posting (all lines) | Strong, atomic | Single ledger DB transaction, row locks on ledger accounts ordered by id |
| Inter-entity posting across ledger shards | Atomic per shard, convergent across shards | All parts locked first (shards ascending, 0 last), secondaries commit, shard 0 commits with inbox + reply; redelivery replays idempotently; reconciliation (ADR-0015) |
| Reservation / capture / release | Strong, atomic | Single account DB transaction, `SELECT … FOR UPDATE` ordered by id |
| Payment creation + idempotency + outbox | Strong, atomic | Single payment DB transaction |
| Saga state + next command | Strong, atomic | Single orchestrator DB transaction |
| Across services (payment ↔ account ↔ ledger) | Eventual, convergent | Saga + outbox + idempotent consumers + reconciliation |
| Reporting, dashboards, notifications, fraud projections, event explorer | Eventual | Kafka projections |
| Event-sourced account balances (incl. time travel) | Eventual, proven by reconciliation | Account stream + snapshots (ADR-0010) |

Isolation level: `READ COMMITTED` + explicit row locks (`SELECT … FOR UPDATE`) and constraint checks for
all money mutations (proven by concurrency tests). Reconciliation queries use `REPEATABLE READ`.

## 9. Database schemas (key tables)

```mermaid
erDiagram
  ACCOUNT ||--o{ FUNDS_RESERVATION : has
  ACCOUNT ||--o{ BALANCE_MOVEMENT : has
  PAYMENT ||--o{ PAYMENT_STATUS_HISTORY : has
  SAGA ||--o{ SAGA_STEP : has
  LEDGER_ACCOUNT ||--o{ JOURNAL_LINE : has
  JOURNAL_ENTRY ||--|{ JOURNAL_LINE : contains
  JOURNAL_ENTRY |o--o| JOURNAL_ENTRY : reverses
  FRAUD_ASSESSMENT ||--o| FRAUD_ALERT : raises
```

**account db**
* `accounts(id uuid pk, customer_id uuid idx, account_number varchar(34) unique, account_type, currency char(3), available_balance numeric(20,4), reserved_balance numeric(20,4) check ≥0, overdraft_limit numeric(20,4) default 0 check ≥0, status ACTIVE|FROZEN|CLOSED, version int, created_at, updated_at, closed_at; CHECK available_balance >= -overdraft_limit)`
* `funds_reservations(id, operation_id varchar unique, payment_id uuid idx, account_id fk, amount numeric check >0, currency, status RESERVED|RELEASED|CAPTURED, destination_account_id null, expires_at, created_at, updated_at)`
* `balance_movements(id bigserial, account_id fk idx, payment_id, operation_id, movement_type RESERVE|RELEASE|CAPTURE_DEBIT|CAPTURE_CREDIT|CREDIT, available_delta, reserved_delta, available_after, reserved_after, created_at)` – append-only.
* `outbox_messages`, `processed_events` (shared schema, §9.1).

**ledger db**
* `ledger_accounts(id uuid, account_ref varchar unique  -- account UUID, SYSTEM:CASH:<CUR>, SYSTEM:FX:<CUR>, SYSTEM:FX_REVENUE:<CUR>, SYSTEM:FX_REVAL:USD, SYSTEM:FX_PNL:USD, customer_id uuid null, account_class LIABILITY|ASSET|INCOME, normal_side DEBIT|CREDIT, currency, allow_negative bool, balance numeric(20,4), version, created_at, updated_at)`
* `fx_revaluation_runs(id, reference unique, run_at, rates jsonb, positions jsonb, net_position_base, previously_booked, delta, entry_id, triggered_by)` – append-only.
* `journal_entries(id uuid, reference varchar unique, entry_type TRANSFER|DEPOSIT|WITHDRAWAL|REFUND|REVERSAL|FX_REVALUATION, payment_id uuid idx, currency, description, reverses_entry_id uuid unique null fk, correlation_id, posted_at)`
* `journal_lines(id bigserial, entry_id fk idx, ledger_account_id fk idx, direction DEBIT|CREDIT, amount numeric check >0, currency, line_no)`
* Triggers: `forbid_mutation()` on both journal tables; `DEFERRABLE INITIALLY DEFERRED` constraint trigger `check_entry_balanced()`.
* Balance convention: `CREDIT`-normal (customer liability) balance = credits − debits; `DEBIT`-normal (cash asset) = debits − credits.
* Shards (ADR-0015): `ledger_account_shards(account_ref pk, shard)` directory in shard 0; extra shards (`LEDGER_SHARDS`, e.g. `finflow_ledger_s1`) have the same schema and hold their tenants' accounts, `SYSTEM:*` accounts and `SYSTEM:INTERSHARD:<peer>:<CUR>` clearing accounts. The account db's `accounts.tenant` names the legal entity.

**payment db**
* `fx_rates(currency pk, mid_per_usd numeric(20,8), updated_at, updated_by)` · `fx_quotes(id, customer_id, source/destination currency, source_amount, mid_rate, rate, destination_amount, mid_destination_amount, spread_bps, expires_at, used_at)`.
* `payments(id uuid, payment_type TRANSFER|WALLET_TRANSFER|DEPOSIT|WITHDRAWAL|REFUND, status, initiator_id uuid idx, source_account_id null, destination_account_id null, amount, currency, destination_amount/destination_currency/fx_rate/fx_mid_rate/fx_quote_id (all or none), description, scheduled_for null idx, original_payment_id null, refunded_amount numeric default 0, cancellation_requested bool, ledger_reference null, failure_code, failure_reason, created_at idx, updated_at, completed_at, version)`
* `payment_status_history(id bigserial, payment_id idx, from_status, to_status, reason_code, reason, actor, saga_step, created_at)` – append-only.
* `idempotency_keys(id, client_id, operation, key, request_fingerprint char(64), response_status int, response_body jsonb, resource_id uuid, created_at, expires_at idx; UNIQUE(client_id, operation, key))`
* `account_directory(account_id pk, customer_id, currency, account_type, status, updated_at)` – projection.

**orchestrator db**
* `sagas(id uuid, payment_id uuid, saga_type, status RUNNING|AWAITING_REVIEW|COMPENSATING|COMPLETED|FAILED|CANCELLED|STUCK, current_step, context jsonb, customer_id, last_command_id uuid, attempts int, next_retry_at idx, failure_code, failure_reason, version, created_at, updated_at, completed_at; UNIQUE(payment_id, saga_type))`
* `saga_steps(id bigserial, saga_id fk idx, step, service, status STARTED|SUCCEEDED|FAILED|COMPENSATED|RETRIED, command_id, reply_event_id, details jsonb, started_at, finished_at)`

**fraud db**: `fraud_assessments(payment_id unique, score, risk_level, decision, rule_hits jsonb, anomaly_score, model_version, explanation jsonb, llm_explanation text)`, `fraud_alerts(id, assessment_id, payment_id, risk_level, status OPEN|APPROVED|REJECTED, reviewer_id, review_notes, reviewed_at)`, `customer_profiles`, `account_profiles`, `payment_observations`, `known_beneficiaries`, `fraud_settings`.

**identity db**: `users(id uuid, email unique, password (PBKDF2/Argon2), first_name, last_name, phone, role, is_active, failed_login_count, locked_until, created_at)`, `customer_profiles`, `token_blacklist_*`, `audit_logs(id, occurred_at idx, service, actor_id idx, actor_role, action idx, resource_type, resource_id, outcome, ip, correlation_id idx, details jsonb)`.

**reporting db**: `event_log(event_id unique, topic, partition, offset, event_type, key, correlation_id idx, occurred_at idx, producer, payload jsonb)`, `payment_facts`, `ledger_line_facts`, `daily_summaries`, `fraud_alert_facts`, `reconciliation_reports`, `reconciliation_discrepancies(status OPEN|ACKNOWLEDGED|RESOLVED, reviewer, notes)`.

### 9.1 Shared messaging tables (every service)
* `outbox_messages(id bigserial pk, event_id uuid unique, topic, message_key, event_type, payload jsonb (full envelope), headers jsonb, status PENDING|PUBLISHED|FAILED, attempts int, last_error text, available_at idx, created_at, published_at)`; partial index on `status='PENDING'`.
* `processed_events(id bigserial, consumer varchar, event_id uuid, event_type, processed_at; UNIQUE(consumer, event_id))`.

## 10. API contracts
Base path `/api/v1`, served via the gateway (`http://localhost:8800`). Full list with schemas and examples:
`docs/api.md` and each service's OpenAPI (`/api/v1/<svc>/docs` through the gateway, aggregated at
`/api/v1/docs`).

### 10.1 Conventions
* Auth: `Authorization: Bearer <access JWT>` (RS256). JWKS: `identity:/.well-known/jwks.json`.
  Claims: `sub` (user id), `role`, `email`, `iss=finflow-identity`, `aud=finflow-api`, `type`, `jti`, `iat`, `exp`.
  Access token TTL 15 min, refresh 7 days, refresh rotation + blacklist.
* Correlation: `X-Correlation-ID` (generated by the gateway if absent, echoed in responses, propagated
  to Kafka envelopes and logs).
* Money-moving POSTs require `Idempotency-Key` (8–128 chars `[A-Za-z0-9_-:.]`); replays return the stored
  response with header `Idempotent-Replayed: true`.
* Pagination: `?page=1&page_size=20` (max 100) → `{"items": [...], "page": 1, "page_size": 20, "total": 0, "total_pages": 0}`.
* Filters: `search`, `date_from`, `date_to` (ISO-8601), `status`, `ordering`.
* Errors (all services):
  ```json
  {"error": {"code": "INSUFFICIENT_FUNDS", "message": "Insufficient available balance", "details": {}, "correlation_id": "…"}}
  ```
  | HTTP | Codes |
  |---|---|
  | 400 | `VALIDATION_ERROR` |
  | 401 | `AUTHENTICATION_REQUIRED`, `TOKEN_INVALID`, `TOKEN_EXPIRED`, `INVALID_CREDENTIALS` |
  | 403 | `PERMISSION_DENIED`, `ACCOUNT_LOCKED` |
  | 404 | `NOT_FOUND` |
  | 409 | `IDEMPOTENCY_KEY_REUSED`, `INVALID_STATE_TRANSITION`, `PAYMENT_NOT_CANCELLABLE`, `CONFLICT` |
  | 422 | `CURRENCY_MISMATCH`, `ACCOUNT_NOT_ACTIVE`, `INSUFFICIENT_FUNDS`, `BUSINESS_RULE_VIOLATION`, `REFUND_EXCEEDS_ORIGINAL` |
  | 428 | `IDEMPOTENCY_KEY_REQUIRED` |
  | 429 | `RATE_LIMITED` |
  | 503 | `SERVICE_UNAVAILABLE`, `CIRCUIT_OPEN` |
  | 500 | `INTERNAL_ERROR` |
* Internal endpoints `/internal/v1/*` require `X-Internal-Token` and are **never** routed by the gateway.

### 10.2 Routing table (gateway)
| Prefix | Upstream |
|---|---|
| `/api/v1/auth`, `/api/v1/users`, `/api/v1/audit`, `/api/v1/admin/settings` | identity |
| `/api/v1/accounts` | account |
| `/api/v1/payments` | payment |
| `/api/v1/sagas` | orchestrator |
| `/api/v1/ledger` | ledger |
| `/api/v1/fraud` | fraud |
| `/api/v1/notifications` | notification |
| `/api/v1/reports`, `/api/v1/reconciliation`, `/api/v1/events`, `/api/v1/dashboard` | reporting |
| `/api/v1/system`, `/api/v1/admin/simulations`, `/api/v1/docs` | gateway itself |

### 10.3 Authorization matrix
| Capability | CUSTOMER | OPERATOR | FRAUD_ANALYST | AUDITOR | ADMIN |
|---|---|---|---|---|---|
| Own accounts / payments / statements | ✅ | – | – | – | – |
| Any account (read) | – | ✅ | ✅ | ✅ | ✅ |
| Freeze / unfreeze / close account | – | ✅ | – | – | ✅ |
| Create transfer / withdrawal / refund | own accounts | – | – | – | – |
| Simulated deposit | own accounts | any | – | – | any |
| Reverse payment | – | ✅ | – | – | ✅ |
| Fraud alerts read / review | – | read | ✅ | read | ✅ |
| Ledger explorer | own lines | ✅ | ✅ | ✅ | ✅ |
| Reconciliation reports / review | – | read | – | read | ✅ |
| Audit logs | – | – | – | ✅ | ✅ |
| Kafka event explorer, service health | – | ✅ | – | ✅ | ✅ |
| Failure simulation, settings, user roles | – | – | – | – | ✅ |

Object-level rule: a customer can access an account, payment, ledger line, statement or notification
only if its `customer_id` equals the token `sub`. Unauthorized object access returns `404` (no
existence leak).

## 11. Cross-cutting concerns
* **Logging**: structlog JSON, keys `service`, `correlation_id`, `trace_id`, `span_id`, sensitive keys
  masked (`password`, `token`, `authorization`, `account_number` → last 4 digits, emails partially).
* **Tracing**: OpenTelemetry SDK → OTLP HTTP → collector → Jaeger; `traceparent` propagated via HTTP and Kafka headers.
* **Metrics**: `/metrics` on every service (Prometheus); Kafka lag via `kafka-exporter` and the reporting lag API.
* **Resilience**: circuit breaker (gateway → upstreams, services → internal HTTP), retries with
  exponential backoff + jitter (`finflow_common.resilience`).
* **Graceful shutdown**: SIGTERM stops consumers after the in-flight message, flushes producers, closes pools.
* **Probes**: `/health/live` (process) and `/health/ready` (DB, Redis, Kafka where relevant).
* **Failure injection**: `finflow_common.chaos` reads Redis keys `chaos:<service>:<fault>` only when
  `CHAOS_ENABLED=true` (demo environment). Faults: `crash_after_commit`, `delay_ms`, `unavailable`,
  `fail_capture`, `fail_publish`, `outbox_delay_ms`, `duplicate_publish`, `fail_processing`, `force_fraud_decision`.

## 12. Repository layout
```
finflow-engine/
├── libs/finflow-common/        shared library (money, events, kafka, outbox, auth, logging, tracing, chaos)
├── services/<name>/            one folder per service: code, tests, Dockerfile, requirements.txt
├── frontend/                   React dashboard
├── infra/                      postgres init, kafka topics, prometheus, grafana, otel, k8s
├── loadtest/                   Locust scenarios and benchmark results
├── docs/                       api.md, events.md, adr/, guides, diagrams
├── docker-compose.yml, Makefile, .env.example, .github/workflows/
```

---

## Türkçe özet

* **Mimari:** Olay güdümlü mikroservis mimarisi. Her servisin kendi veritabanı ve kendi veritabanı
  kullanıcısı vardır; hiçbir servis başka bir servisin veritabanını okumaz veya değiştirmez. Servisler
  arası iletişim Kafka üzerinden (komutlar ve alan olayları) yapılır.
* **Bakiyeler neden iki yerde?** Defter (Ledger) servisi finansal doğruluğun tek kaynağıdır. Hesap
  (Account) servisi düşük gecikmeli yetkilendirme ve fon *rezervasyonu* için operasyonel bakiyeleri
  tutar ve çift harcamayı engeller. Mutabakat servisi iki tarafın eşleştiğini periyodik olarak doğrular;
  uyumsuzlukları raporlar, asla otomatik düzeltmez.
* **Para kuralları:** Python'da `Decimal`, PostgreSQL'de `NUMERIC(20,4)`, JSON'da metin (`"200.00"`).
  JSON sayısı olarak gönderilen tutarlar reddedilir.
* **Değişmezler (INV-1…INV-14):** Her kayıt dengelidir, yevmiye kayıtları değiştirilemez, her referans
  bir kez işlenir, her kayıt en fazla bir kez ters çevrilir, bakiyeler CHECK kısıtları ve satır kilitleriyle
  korunur, her olay tüketici başına en fazla bir kez uygulanır, tamamlanan her ödeme geçerli bir defter
  kaydına sahiptir.
* **Ödeme yaşam döngüsü:** Geçiş tablosu tek doğruluk kaynağıdır; her geçiş aynı işlemde durum geçmişine
  ve outbox'a yazılır.
* **Saga:** Doğrulama → dolandırıcılık kontrolü → fon rezervasyonu → defter kaydı → tahsil (capture) →
  tamamlama → bildirim. Hata durumunda rezervasyon serbest bırakılır, gerekirse ters defter kaydı
  oluşturulur, durum güncellenir ve hata olayı yayımlanır. Saga durumu kalıcıdır; zaman aşımına uğrayan
  adımlar aynı komut kimliğiyle yeniden gönderilir (alıcılar idempotenttir). Zaman aşımı, defter adımı
  için asla "başarısız" anlamına gelmez.
* **Mesajlaşma:** Tüm ödeme mesajları `payment_id` ile anahtarlanır (ödeme başına sıralama garantisi);
  farklı topic'ler ve anahtarlar arasında sıralama garantisi yoktur. En az bir kez teslim (at-least-once)
  tek başına "tam olarak bir kez iş etkisi" sağlamaz; bu, inbox tablosu ve doğal benzersiz anahtarlarla
  (referans, operation_id) elde edilir. Hatalı mesajlar üstel geri çekilmeli retry topic'ine, azami
  denemeden sonra DLQ'ya gider. Worker üreticileri transaction kullanır: relay partisi tek transaction'dır
  (`read_committed` tüketici ya hepsini ya hiçbirini görür), retry/DLQ taşıması okunan ofsetle aynı transaction'da
  commit edilir. Her olay tipi şema kaydında (Karapace) `finflow.<olay>.v<sürüm>` subject'iyle
  `BACKWARD_TRANSITIVE` uyumlulukla kayıtlıdır; CI uyumsuz değişikliği reddeder (ADR-0009). Alternatif olarak
  Debezium outbox'ları WAL'dan yayımlayabilir (ADR-0010); raporlama, hesap bakiyelerini anlık görüntülü bir olay
  akışından katlar ve geçmişteki herhangi bir anın bakiyesini gösterebilir.
* **Ölçekleme:** Worker'lar yatay ölçeklenir (`<SERVİS>_WORKER_REPLICAS`, topic başına 6 partition'a kadar).
  Tüketiciler `range` atamasıyla her topic'i kopyalara eşit böler; outbox relay'lerinden aynı anda yalnızca biri
  yayımlar (servis başına işlem kapsamlı advisory lock), böylece anahtar bazlı sıralama korunur. Raporlama
  projeksiyonu mesajları toplu işler (`CONSUMER_BATCH_SIZE`, varsayılan 200: N olay için tek commit, her olay bir
  savepoint); finansal tüketiciler mesaj başına tek işlemde kalır.
* **Parçalı defter (ADR-0015):** Her hesap grubun bir şirketine (kiracı) aittir; her şirketin defteri kendi
  veritabanında (parçasında) tutulur. Şirketler arası kayıt parça başına bölünür, her parça kendi içinde dengededir
  ve `SYSTEM:INTERSHARD` takas hesapları birbirini aynalar (INV-14). Parçalar sırayla kilitlenir; ikincil parçalar
  önce, parça 0 inbox ve yanıtla birlikte en son commit edilir. Arada çökmede yeniden teslim kaydı tamamlar.
* **Tutarlılık sınırları:** Defter kaydı, rezervasyon/tahsil, ödeme oluşturma ve saga durumu kendi
  veritabanlarında güçlü (atomik) tutarlılığa sahiptir; servisler arası akış, raporlar, bildirimler ve
  projeksiyonlar nihai (eventual) tutarlıdır.
* **API kuralları:** Sürümlü REST (`/api/v1`), RS256 JWT, `X-Correlation-ID`, para hareketi yapan
  isteklerde `Idempotency-Key`, standart sayfalama ve hata formatı, rol ve nesne düzeyinde yetkilendirme
  (yetkisiz nesne erişimi varlık bilgisini sızdırmamak için `404` döner).
