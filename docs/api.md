# FinFlow API Contract / API Sözleşmesi

Base URL (via gateway / gateway üzerinden): `http://localhost:8800/api/v1`.
Conventions (auth, errors, pagination, idempotency) are defined in `ARCHITECTURE.md §10`.
Kurallar (kimlik doğrulama, hatalar, sayfalama, idempotency) `ARCHITECTURE.md §10` içindedir.

All monetary amounts are **strings**. All timestamps are ISO-8601 UTC. IDs are UUIDs.
Tüm tutarlar **metin** olarak, tüm zamanlar ISO-8601 UTC olarak gönderilir.

Paginated lists always return / Sayfalı listeler her zaman şunu döner:
```json
{"items": [], "page": 1, "page_size": 20, "total": 0, "total_pages": 0}
```

---

## 1. Identity (`identity`, port 8801)

### POST /auth/register  (public)
```json
// request
{"email": "alice@example.test", "password": "S3cure!pass", "first_name": "Alice", "last_name": "Doe",
 "phone": "+905551112233", "preferred_language": "en"}
// 201
{"user": {"id": "…", "email": "alice@example.test", "first_name": "Alice", "last_name": "Doe", "role": "CUSTOMER",
          "preferred_language": "en", "created_at": "…"},
 "tokens": {"access": "<jwt>", "refresh": "<jwt>", "token_type": "Bearer", "expires_in": 900}}
```
Password policy: ≥ 10 chars, upper, lower, digit, symbol. Self-registration always yields `CUSTOMER`.

### POST /auth/login  (public)
`{"email": "…", "password": "…"}` → `200 {"user": {...}, "tokens": {...}}`.
Errors: `401 INVALID_CREDENTIALS`; `403 ACCOUNT_LOCKED` after 5 failures (15 min lock).

### Single sign-on (OIDC, public) / Tek oturum açma
* `GET /auth/oidc/config` → `{"enabled": bool, "provider": "Dex"}`
* `POST /auth/oidc/start` `{"redirect_uri": "http://localhost:5173/auth/callback"}` → `{"authorization_url", "state"}`
  (PKCE S256; the redirect URI must be in `OIDC_REDIRECT_URIS`, else `400`; SSO off → `404`).
* `POST /auth/oidc/callback` `{"code", "state"}` → `200 {"user", "tokens", "new_user"}`; `401 INVALID_CREDENTIALS` for
  an unknown/used/expired state, an invalid ID token (signature, issuer, audience, expiry, nonce), an unverified
  e-mail or a locked/inactive user. See ADR-0012.

### POST /auth/refresh  (public)
`{"refresh": "<jwt>"}` → `200 {"tokens": {...}}` (rotation: the old refresh token is blacklisted).

### POST /auth/logout
`{"refresh": "<jwt>"}` → `204`.

### GET /auth/me · PATCH /auth/me
User object + `profile` `{"date_of_birth", "address_line", "city", "country", "kyc_status": "SIMULATED_VERIFIED"}`.

### GET /users  (ADMIN)  · PATCH /users/{id}  (ADMIN: `{"role": "OPERATOR", "is_active": true}`)
### POST /users  (ADMIN: create staff user `{"email","password","first_name","last_name","role"}`)

### GET /audit/logs  (AUDITOR, ADMIN)
Filters: `service`, `actor_id`, `action`, `resource_type`, `resource_id`, `outcome`, `correlation_id`, `date_from`, `date_to`, `search`.
```json
{"items": [{"id": "…", "occurred_at": "…", "service": "payment-service", "actor_id": "…", "actor_role": "CUSTOMER",
            "action": "payment.transfer.create", "resource_type": "payment", "resource_id": "…",
            "outcome": "SUCCESS", "ip": "10.0.0.1", "correlation_id": "…", "details": {}}], "...": "..."}
```

### GET /admin/settings · PUT /admin/settings/{key}  (ADMIN)
`{"items": [{"key": "maintenance_banner", "value": {...}, "description": "…", "updated_at": "…", "updated_by": "…"}]}`

### GET /.well-known/jwks.json  (public, not under /api/v1)

Every service also serves its OpenAPI document at `/openapi.json` (FastAPI default; Django via drf-spectacular) for gateway aggregation.

---

## 2. Accounts (`account`, port 8802)

Account object / Hesap nesnesi:
```json
{"id": "…", "customer_id": "…", "account_number": "FF12 3456 7890 1234 56", "account_type": "CHECKING",
 "currency": "USD", "available_balance": "1000.00", "reserved_balance": "0.00", "overdraft_limit": "0.00",
 "status": "ACTIVE", "nickname": "Main", "tenant": "finflow", "created_at": "…", "updated_at": "…", "closed_at": null}
```
For customers the list shows full numbers of their own accounts; staff views mask nothing except in logs.

| Method & path | Roles | Notes |
|---|---|---|
| `GET /accounts` | customer (own), staff | filters `customer_id` (staff), `account_type`, `currency`, `status`, `search` |
| `POST /accounts` | CUSTOMER | `{"account_type": "CHECKING", "currency": "USD", "nickname": "Main", "tenant": "acme"}` → 201 account; `tenant` optional (default = first of `TENANTS`), 400 if unknown |
| `GET /accounts/tenants` | authenticated | legal entities of the group accounts can be opened in: `{"items": ["finflow", "acme"], "default": "finflow"}` – grup şirketleri (ADR-0015) |
| `GET /accounts/{id}` | owner, staff | 404 if not owner |
| `GET /accounts/{id}/balance` | owner, staff | `{"account_id","currency","available_balance","reserved_balance","total_balance","as_of"}` |
| `GET /accounts/{id}/transactions` | owner, staff | balance movements, paginated, `date_from/date_to` |
| `POST /accounts/{id}/freeze` | OPERATOR, ADMIN | `{"reason": "…"}` → account |
| `POST /accounts/{id}/unfreeze` | OPERATOR, ADMIN | |
| `POST /accounts/{id}/close` | owner, OPERATOR, ADMIN | 422 `BUSINESS_RULE_VIOLATION` unless both balances are zero |
| `GET /accounts/lookup?account_number=…` | CUSTOMER | resolves a beneficiary: `{"account_id","account_type","currency","holder_initials","status"}` (no balances) |

Movement object: `{"id", "account_id", "payment_id", "operation_id", "movement_type", "available_delta", "reserved_delta", "available_after", "reserved_after", "created_at"}`.

Internal (`X-Internal-Token`, not routed by gateway):
* `GET /internal/v1/balances?page=&page_size=` → `{"items":[{"account_id","customer_id","currency","available_balance","reserved_balance","status"}], …}`
* `GET /internal/v1/accounts/{id}` → `{"account_id","customer_id","account_number","currency","account_type","status"}`
* `GET /internal/v1/accounts/by-number/{account_number}` → same shape (account number without spaces)
* `GET /internal/v1/reservations/expired` → `{"items":[{"operation_id","payment_id","account_id","amount","currency","expires_at"}]}`
* `GET /internal/v1/outbox/stats` → `{"service","pending","failed","published","oldest_pending_age_seconds"}`

---

## 3. Payments (`payment`, port 8803)

Payment object / Ödeme nesnesi:
```json
{"id": "…", "payment_type": "TRANSFER", "status": "PROCESSING", "initiator_id": "…",
 "source_account_id": "…", "destination_account_id": "…", "amount": "200.00", "currency": "USD",
 "description": "Rent", "scheduled_for": null, "original_payment_id": null, "refunded_amount": "0.00",
 "cancellation_requested": false, "ledger_reference": null, "failure_code": null, "failure_reason": null,
 "created_at": "…", "updated_at": "…", "completed_at": null,
 "status_history": [{"from_status": null, "to_status": "CREATED", "reason_code": null, "reason": null,
                     "actor": "customer:…", "saga_step": null, "created_at": "…"}]}
```
`status_history` is included in `GET /payments/{id}` only.

| Method & path | Roles | Body / notes |
|---|---|---|
| `POST /payments/transfers` | CUSTOMER | `Idempotency-Key` required. `{"source_account_id","destination_account_id" \| "destination_account_number","amount":"200.00","currency":"USD","description":"…","scheduled_for":null,"fx_quote_id":null}` → `202` payment. Wallet→wallet transfers get type `WALLET_TRANSFER` automatically. Destination in another currency → `fx_quote_id` required (`422 FX_QUOTE_REQUIRED / FX_QUOTE_INVALID / FX_QUOTE_EXPIRED`); the payment then carries `destination_amount`, `destination_currency`, `fx_rate`, `fx_mid_rate`, `fx_quote_id`. |
| `GET /payments/fx/rates` | any user | `{"base_currency":"USD","spread_bps":50,"rates":{"EUR":"0.92000000",…},"updated_at":"…"}` (units per 1 USD) |
| `POST /payments/fx/quotes` | CUSTOMER | `{"source_currency":"USD","destination_currency":"EUR","amount":"100.00"}` → `201 {"id","rate":"0.91540000","mid_rate":"0.92000000","destination_amount":"91.54","fx_revenue":"0.46","spread_bps":50,"expires_at":"…"}` – single use, 60 s |
| `PUT /payments/fx/rates/{currency}` | ADMIN | `{"mid_rate":"0.90"}` – audited (`fx.rate.update`) |
| `POST /payments/deposits` | CUSTOMER (own), OPERATOR, ADMIN | `Idempotency-Key`. `{"account_id","amount","currency","description"}` → 202 (simulated cash-in, max 50,000.00 per deposit for customers) |
| `POST /payments/withdrawals` | CUSTOMER (own) | `Idempotency-Key`. `{"account_id","amount","currency","description"}` → 202 |
| `GET /payments` | customer (own: initiator or either account), staff | filters `status`, `payment_type`, `account_id`, `date_from`, `date_to`, `search` (id/description), `ordering` (`-created_at` default) |
| `GET /payments/{id}` | owner, staff | payment + `status_history` |
| `POST /payments/{id}/cancel` | initiator, OPERATOR, ADMIN | `{"reason"}` → `200` payment (CANCELLED) or `202` (cancellation requested) or `409 PAYMENT_NOT_CANCELLABLE` |
| `POST /payments/{id}/reverse` | OPERATOR, ADMIN | `Idempotency-Key`. `{"reason"}` → `202` (status REVERSING) or `409 INVALID_STATE_TRANSITION` |
| `POST /payments/{id}/refund` | recipient (owner of destination account) | `Idempotency-Key`. `{"amount","reason"}` → `202` new REFUND payment; `422 REFUND_EXCEEDS_ORIGINAL` |

Replayed responses carry `Idempotent-Replayed: true`. Same key with a different body → `409 IDEMPOTENCY_KEY_REUSED`.

Internal:
* `GET /internal/v1/payments/pending?older_than_seconds=300` → items of non-terminal payments older than N seconds
* `GET /internal/v1/payments/completed?since=<iso>` → `{"items":[{"payment_id","ledger_reference","amount","currency","completed_at"}]}`
* `GET /internal/v1/fx/rates` → the rate book (used by the ledger's FX revaluation)
* `GET /internal/v1/outbox/stats`

---

## 4. Sagas (`orchestrator`, port 8804)

| Method & path | Roles | Notes |
|---|---|---|
| `GET /sagas` | OPERATOR, AUDITOR, ADMIN | filters `status`, `saga_type`, `payment_id` |
| `GET /sagas/stats` | staff | `{"active": 3, "by_status": {"RUNNING": 2, "AWAITING_REVIEW": 1, "STUCK": 0, ...}, "by_type": {...}}` |
| `GET /sagas/{payment_id}` | payment owner, staff | latest saga for the payment (+ reversal saga) with steps |
| `POST /sagas/{saga_id}/retry` | ADMIN | resumes a `STUCK` saga: resets attempts and re-sends the current step's command |

Saga object:
```json
{"id": "…", "payment_id": "…", "saga_type": "TRANSFER", "status": "COMPLETED", "current_step": "COMPLETE",
 "attempts": 0, "failure_code": null, "failure_reason": null, "created_at": "…", "updated_at": "…", "completed_at": "…",
 "steps": [{"step": "VALIDATE_ACCOUNTS", "service": "account-service", "status": "SUCCEEDED",
            "command_id": "…", "reply_event_id": "…", "details": {}, "started_at": "…", "finished_at": "…"}]}
```
`GET /sagas/{payment_id}` returns `{"items": [saga, …]}` (forward saga first, then reversal saga if any).

Internal: `GET /internal/v1/sagas/stuck`, `GET /internal/v1/sagas/stats`, `GET /internal/v1/outbox/stats`.

---

## 5. Ledger (`ledger`, port 8805)

Entry object / Kayıt nesnesi:
```json
{"id": "…", "reference": "PAY-…", "entry_type": "TRANSFER", "payment_id": "…", "currency": "USD", "shard": 0,
 "description": "…", "reverses_entry_id": null, "reversed_by_entry_id": null, "correlation_id": "…", "posted_at": "…",
 "lines": [{"line_no": 1, "account_ref": "…", "ledger_account_id": "…", "direction": "DEBIT", "amount": "200.00"},
           {"line_no": 2, "account_ref": "…", "ledger_account_id": "…", "direction": "CREDIT", "amount": "200.00", "currency": "USD"}]}
```

| Method & path | Roles | Notes |
|---|---|---|
| `GET /ledger/entries` | customer (entries touching own accounts), staff | filters `account_id`, `payment_id`, `reference`, `entry_type`, `currency`, `date_from`, `date_to` |
| `GET /ledger/entries/{id}` | owner, staff | |
| `GET /ledger/accounts` | staff | ledger accounts with balances (`account_ref`, `account_class`, `normal_side`, `currency`, `balance`, `allow_negative`) |
| `GET /ledger/accounts/{account_ref}/balance` | owner, staff | `{"account_ref","currency","balance","total_debits","total_credits","entry_count"}` |
| `GET /ledger/fx/positions` | OPERATOR, AUDITOR, ADMIN | FX position per currency with its USD value, net position, booked and unbooked revaluation |
| `GET /ledger/fx/revaluations` · `POST /ledger/fx/revaluations` | read: OPERATOR, AUDITOR, ADMIN · run: OPERATOR, ADMIN | revaluation runs; a run books `SYSTEM:FX_REVAL:USD` ↔ `SYSTEM:FX_PNL:USD` for the change |
| `GET /ledger/trial-balance` | OPERATOR, AUDITOR, ADMIN | `{"currencies":[{"currency","total_debits","total_credits","difference","balanced": true}], "all_balanced": true, "entry_count": 10, "generated_at": "…", "shards":[{"shard","balanced","entry_count"}], "intershard":[{"shard","peer","currency","balance","peer_balance","mirrored"}]}` – `all_balanced` also requires every shard balanced and every clearing pair mirrored |

**Shards (ADR-0015):** with `LEDGER_SHARDS` set, an inter-entity entry has one part per shard, all with the same
`reference` and `payment_id`; lists and `/entries?payment_id=` return every part, each with its `shard`. In
`/ledger/accounts` and the balances report, `SYSTEM:*` accounts of shards other than 0 appear as `ref@<shard>`.
Parçalı defterde şirketler arası kaydın her parçası ayrı listelenir (`shard` alanı).

Internal:
* `GET /internal/v1/trial-balance` (same as public)
* `GET /internal/v1/balances` → `{"items":[{"account_ref","customer_id","currency","balance","computed_balance"}]}` (`computed_balance` recomputed from lines)
* `POST /internal/v1/references/check` `{"references": ["PAY-…"]}` → `{"missing": []}`
* `GET /internal/v1/outbox/stats`

---

## 6. Fraud (`fraud`, port 8806)

Alert object / Uyarı nesnesi:
```json
{"id": "…", "payment_id": "…", "risk_level": "HIGH", "risk_score": 72, "decision": "REVIEW", "status": "OPEN",
 "//status": "OPEN | APPROVED | REJECTED | AUTO_APPROVED (MEDIUM, informational) | AUTO_REJECTED (CRITICAL)",
 "customer_id": "…", "amount": "9000.00", "currency": "USD", "anomaly_score": 0.61, "model_version": "iforest-v1",
 "rule_hits": [{"rule": "LARGE_AMOUNT", "score": 30, "description": "Amount is 12x the customer's average",
                "description_tr": "Tutar, müşterinin ortalamasının 12 katı", "details": {}}],
 "explanation": {"summary": "…", "summary_tr": "…", "top_factors": ["…"]},
 "llm_explanation": null, "reviewer_id": null, "review_notes": null, "reviewed_at": null, "created_at": "…"}
```

| Method & path | Roles | Notes |
|---|---|---|
| `GET /fraud/alerts` | FRAUD_ANALYST, ADMIN (rw); OPERATOR, AUDITOR (read) | filters `status`, `risk_level`, `date_from`, `date_to`, `search` |
| `GET /fraud/alerts/{id}` | same | |
| `POST /fraud/alerts/{id}/review` | FRAUD_ANALYST, ADMIN | `{"decision": "APPROVE" \| "REJECT", "notes": "…"}` → alert; 409 if already reviewed |
| `POST /fraud/alerts/{id}/explain` | FRAUD_ANALYST, ADMIN | generates/returns `llm_explanation` (LLM or deterministic fallback) |
| `GET /fraud/assessments/{payment_id}` | payment staff + analyst | assessment object |
| `GET /fraud/stats` | staff | `{"risk_distribution": {"LOW": 10, "MEDIUM": 3, "HIGH": 1, "CRITICAL": 0}, "decisions": {...}, "open_alerts": 1, "model": {"version", "trained_at", "educational": true}}` |
| `GET /fraud/settings` · `PUT /fraud/settings` | ADMIN | `{"medium_threshold": 30, "high_threshold": 60, "critical_threshold": 85, "large_amount": "5000.00", "velocity_window_minutes": 10, "velocity_max_count": 5, "llm_enabled": false}` |

---

## 7. Notifications (`notification`, port 8807)
* `GET /notifications` (own) → items `{"id","template","subject","body","subject_tr","body_tr","channel","status","payment_id","read_at","created_at"}`
* `POST /notifications/{id}/read` → notification
* `GET /notifications/unread-count` → `{"count": 2}`

---

## 8. Reporting (`reporting`, port 8808)

| Method & path | Roles | Notes |
|---|---|---|
| `GET /dashboard/metrics?window=24h` | any (customers get own scope) | see below |
| `GET /dashboard/timeseries?window=24h&bucket=1h` | any (scoped) | `{"items":[{"bucket_start","volume","completed","failed","pending"}]}` |
| `GET /dashboard/kafka-lag` | staff | `{"items":[{"group","topic","lag","partitions"}], "total_lag": 0}` |
| `GET /reports/transactions` | scoped | history (payment facts) with filters; `format=csv\|pdf` → file download |
| `GET /reports/statements?account_id=&date_from=&date_to=&format=json\|csv\|pdf` | owner, staff | `{"account_id","currency","opening_balance","closing_balance","total_debits","total_credits","lines":[{"posted_at","reference","description","direction","amount","balance_after"}]}` |
| `GET /reports/accounts/{id}/state?at=<iso>` | owner, staff | Event-sourced state (latest snapshot + later events; `at` = time travel): `{"account_id","as_of","currency","status","balance","available","reserved","version","snapshot_seq","events_replayed","opened_at","last_event_at"}` – olay kaynaklı durum |
| `GET /reports/accounts/{id}/events?limit=` | owner, staff | Account stream, newest first: `{"items":[{"seq","kind":"OPENED\|STATUS\|RESERVED\|RELEASED\|DEBITED\|CREDITED","amount","currency","status","source_event_type","source_event_id","payment_id","occurred_at"}]}` – hesap akışı |
| `GET /reports/daily-summary?date_from&date_to&format=` | staff | `{"items":[{"date","currency","payment_count","completed_count","failed_count","volume","avg_latency_ms"}]}` |
| `GET /reports/failed-payments?format=` | staff | |
| `GET /reports/fraud-alerts?format=` | staff | |
| `GET /reconciliation/reports` | OPERATOR, AUDITOR, ADMIN | `{"items":[{"id","status","started_at","finished_at","discrepancy_count","checks":{...}}]}` |
| `GET /reconciliation/reports/{id}` | same | + `discrepancies` |
| `POST /reconciliation/run` | ADMIN | runs synchronously (≤ 30 s) → report |
| `GET /reconciliation/discrepancies?status=OPEN` | same | |
| `POST /reconciliation/discrepancies/{id}/review` | ADMIN | `{"status": "ACKNOWLEDGED" \| "RESOLVED", "notes": "…"}` |
| `GET /events` | OPERATOR, AUDITOR, ADMIN | event explorer: filters `topic`, `event_type`, `correlation_id`, `key`, `producer`, `date_from`, `date_to`, `search` |
| `GET /events/{event_id}` | same | full envelope + Kafka coordinates |
| `GET /events/topics` | same | `{"items":[{"topic","count","last_event_at"}]}` |

`GET /dashboard/metrics` response:
```json
{"window": "24h", "scope": "global",
 "total_volume": [{"currency": "USD", "amount": "12345.00"}],
 "successful_transactions": 120, "failed_transactions": 4, "pending_transactions": 2,
 "success_rate": 0.9677, "avg_processing_latency_ms": 840.5, "transactions_per_second": 0.41,
 "flagged_transactions": 6, "risk_distribution": {"LOW": 100, "MEDIUM": 15, "HIGH": 4, "CRITICAL": 1},
 "kafka_consumer_lag": 0, "active_sagas": 2, "generated_at": "…"}
```
Customers receive `"scope": "customer"` and only their own figures (`kafka_consumer_lag` and `active_sagas` are `null`).

Reconciliation `checks` keys: `trial_balance`, `account_vs_ledger`, `pending_payments`, `stuck_sagas`, `outbox_backlog`, `expired_reservations`, `completed_without_ledger`, `event_sourced_balances`; each `{"status": "PASS" | "FAIL" | "ERROR", "details": {...}}`.
Discrepancy: `{"id","report_id","check","severity":"LOW|MEDIUM|HIGH|CRITICAL","resource_type","resource_id","expected","actual","message","status","reviewer_id","notes","created_at","reviewed_at"}`.

---

## 9. Gateway (`gateway`, port 8800)

| Method & path | Roles | Notes |
|---|---|---|
| `GET /system/health` | OPERATOR, AUDITOR, ADMIN | `{"status":"ok\|degraded","services":[{"name","url","status","latency_ms","checks":{...},"circuit":"CLOSED"}],"infrastructure":{"redis":"ok","kafka":"ok"}}` |
| `GET /system/outbox` | OPERATOR, AUDITOR, ADMIN | `{"items":[{"service","pending","failed","published","oldest_pending_age_seconds"}]}` aggregated from every service's internal outbox stats |
| `GET /system/info` | public | `{"name":"FinFlow","version","environment","educational_simulation":true,"chaos_enabled":true}` |
| `GET /docs` | public | aggregated OpenAPI UI; `/openapi.json` merged spec |
| `GET /admin/simulations` | ADMIN | `{"scenarios":[{"id","name","name_tr","description","description_tr"}],"active_faults":[{"service","fault","value","ttl_seconds"}],"known_faults":{...}}` |
| `POST /admin/simulations/faults` | ADMIN | `{"service":"ledger","fault":"unavailable","value":"1","ttl_seconds":120}` |
| `DELETE /admin/simulations/faults?service=&fault=` | ADMIN | clear faults |
| `POST /admin/simulations/{scenario_id}/run` | ADMIN | → `202 {"run_id"}` |
| `GET /admin/simulations/runs/{run_id}` | ADMIN | `{"run_id","scenario_id","status":"RUNNING\|PASSED\|FAILED","started_at","finished_at","steps":[{"at","message","message_tr","status","data"}],"verification":{...}}` |
| `GET /admin/simulations/runs` | ADMIN | recent runs |

Scenario ids: `duplicate-request-timeout`, `payment-service-crash`, `ledger-outage`, `kafka-interruption`, `duplicate-events`, `delayed-delivery`, `fraud-rejection`, `concurrent-withdrawals`, `saga-failure`, `notification-failure`, `network-timeout`.
