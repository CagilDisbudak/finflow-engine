# FinFlow Fraud Service / Dolandırıcılık Servisi

> **EDUCATIONAL SIMULATION – not a validated production fraud detector.** Rules plus an Isolation Forest
> trained on synthetic data; see [MODEL_CARD.md](MODEL_CARD.md). Every API response that carries model
> output includes `model.educational: true`.
>
> **EĞİTİM AMAÇLI SİMÜLASYON – doğrulanmış bir üretim dolandırıcılık tespit sistemi değildir.**

| | |
|---|---|
| Package / Paket | `fraud_service` (FastAPI + SQLAlchemy + Alembic) |
| Port | 8806 (`/api/v1/fraud/*`, `/internal/v1/*`, `/health/*`, `/metrics`) |
| Database | `finflow_fraud` |
| Consumer group | `fraud-service` (retry: `retry.fraud-service`, DLQ: `dlq.fraud-service`) |
| Chaos key prefix | `chaos:fraud:*` (`force_fraud_decision`, `unavailable`, relay faults) |

## Flow / Akış
1. **Projections** (inbox-deduplicated) from `customer.registered`, `account.created`,
   `payment.requested`, `payment.status_changed` → customer/account profiles, payment observations,
   known beneficiaries (source→destination pairs with a COMPLETED payment), failed attempts.
2. **`fraud.evaluate_payment`** (topic `fraud.commands`): rules + anomaly model → assessment (+ alert)
   → `fraud.checked` in the outbox, same transaction. Idempotent per `payment_id`: a re-sent command
   (new event id) re-emits the stored result as a new `fraud.checked`.
3. **Review**: `POST /fraud/alerts/{id}/review` on an `OPEN` alert writes `fraud.reviewed` (with the
   saga id stored from the command) and an `audit.recorded` event in one transaction.

## Rules (default scores) / Kurallar
| Rule | Fires when | Score |
|---|---|---|
| `LARGE_AMOUNT` | amount ≥ `large_amount` (30) and/or ≥ `large_amount_ratio` × customer average (25); both 40 | 25–40 |
| `VELOCITY` | > `velocity_max_count` payments within `velocity_window_minutes` (incl. this one) | 25–35 |
| `NEW_ACCOUNT` | source account or customer younger than `new_account_days` | 15–25 |
| `SPENDING_PATTERN_CHANGE` | amount z-score ≥ `zscore_threshold` (needs `min_history`) | 20–25 |
| `REPEATED_FAILURES` | ≥ `failed_attempts_threshold` failed payments in 24 h | 20–30 |
| `NEW_BENEFICIARY` | first transfer to a third-party destination (20 if that account is new) | 10–20 |
| `UNUSUAL_FREQUENCY` | hour never used before and/or today's count > `unusual_daily_multiplier` × daily average | 10–20 |
| `SIMULATION_OVERRIDE` | `chaos:fraud:force_fraud_decision` = APPROVE/REVIEW/REJECT (demo only) | 0 |

Each hit is a `RuleHit(rule, score, description, description_tr, details)`.
`risk_score = min(100, Σ rule scores + round(anomaly_norm · 30))`; LOW < 30 ≤ MEDIUM < 70 ≤ HIGH < 85 ≤
CRITICAL. Decisions LOW/MEDIUM → APPROVE, HIGH → REVIEW, CRITICAL → REJECT. Alerts: MEDIUM →
`AUTO_APPROVED` (informational), HIGH → `OPEN` (saga waits), CRITICAL → `AUTO_REJECTED`.
A forced (chaos) decision sets the matching level and clamps the score into that band.

## API (docs/api.md §6)
| Method & path | Roles |
|---|---|
| `GET /api/v1/fraud/alerts` (`status`, `risk_level`, `date_from`, `date_to`, `search`, `page`, `page_size`) | FRAUD_ANALYST, ADMIN, OPERATOR, AUDITOR |
| `GET /api/v1/fraud/alerts/{id}` | same |
| `POST /api/v1/fraud/alerts/{id}/review` `{"decision": "APPROVE"\|"REJECT", "notes"}` (409 unless OPEN) | FRAUD_ANALYST, ADMIN |
| `POST /api/v1/fraud/alerts/{id}/explain[?refresh=true]` | FRAUD_ANALYST, ADMIN |
| `GET /api/v1/fraud/assessments/{payment_id}` | FRAUD_ANALYST, ADMIN, OPERATOR, AUDITOR |
| `GET /api/v1/fraud/stats` | staff |
| `GET` / `PUT /api/v1/fraud/settings` (partial update, validated ordering, audited) | ADMIN |
| `GET /internal/v1/outbox/stats` | `X-Internal-Token` |

## LLM explanations (optional) / LLM açıklamaları (isteğe bağlı)
Used only when `llm_enabled` is true in settings **and** a provider is configured; they never influence
decisions, balances or the saga. Only non-PII data (features, rule hits, scores) is sent.

| Variable | Default |
|---|---|
| `FRAUD_LLM_PROVIDER` | `none` (`anthropic` \| `openai_compatible`) |
| `FRAUD_LLM_MODEL` | `claude-opus-5-5` |
| `ANTHROPIC_API_KEY` | – (Anthropic SDK; otherwise SDK credential discovery) |
| `FRAUD_LLM_BASE_URL`, `FRAUD_LLM_API_KEY` | – (OpenAI-compatible `/chat/completions`) |
| `FRAUD_LLM_TIMEOUT_SECONDS` | `20` |

On `none` or any failure (timeout, HTTP error, refusal, empty output) a deterministic EN + TR template is
stored with `source: "template"` and a `fallback_reason`.

## Running / Çalıştırma
```bash
# from services/fraud
../../.venv/bin/python -m fraud_service.ml.train           # (re)train iforest-v1 (deterministic)
DATABASE_URL=postgresql+psycopg://finflow:finflow@localhost:15432/finflow_fraud alembic upgrade head
uvicorn fraud_service.main:app --port 8806                  # API
python -m fraud_service.worker                              # consumers + outbox relay
```
Docker: `entrypoint.sh api|worker|migrate|train` (build context = repository root).

## Tests / Testler
```bash
cd services/fraud && ../../.venv/bin/python -m pytest --cov=fraud_service --cov-report=term-missing
../../.venv/bin/ruff check .
```
Integration tests create and drop the `test_fraud` database on the shared PostgreSQL
(`TEST_DB_ADMIN_URL`, default `postgresql+psycopg://finflow:finflow@localhost:15432/finflow`).
