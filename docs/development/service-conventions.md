# Service Conventions / Servis Kuralları

Every backend service follows these conventions so that Docker Compose, Kubernetes, CI and the
gateway can treat them uniformly. / Tüm servisler bu kurallara uyar.

## 1. Names, ports, databases

| Service | Folder | Python package | Framework | Port | Database | Consumer group |
|---|---|---|---|---|---|---|
| gateway | `services/gateway` | `gateway_service` | FastAPI | 8800 | – | – |
| identity | `services/identity` | `identity_service` (project) + apps | Django/DRF | 8801 | `finflow_identity` | `identity-service` |
| account | `services/account` | `account_service` (project) + `accounts` app | Django/DRF | 8802 | `finflow_account` | `account-service` |
| payment | `services/payment` | `payment_service` | FastAPI + Celery | 8803 | `finflow_payment` | `payment-service` |
| orchestrator | `services/orchestrator` | `orchestrator_service` | FastAPI | 8804 | `finflow_orchestrator` | `orchestrator-service` |
| ledger | `services/ledger` | `ledger_service` | FastAPI | 8805 | `finflow_ledger` | `ledger-service` |
| fraud | `services/fraud` | `fraud_service` | FastAPI | 8806 | `finflow_fraud` | `fraud-service` |
| notification | `services/notification` | `notification_service` | FastAPI | 8807 | `finflow_notification` | `notification-service` |
| reporting | `services/reporting` | `reporting_service` (project) + apps | Django/DRF + Celery | 8808 | `finflow_reporting` | `reporting-service` |

Producer name in envelopes = consumer group name (e.g. `ledger-service`).
Python packages have unique names so all services can share one dev virtualenv.

## 2. Layout

FastAPI service:
```
services/<svc>/
├── Dockerfile            # build context = repository root
├── entrypoint.sh         # roles: api | worker | celery | migrate
├── requirements.txt      # service-specific deps (finflow-common installed separately)
├── pyproject.toml        # pytest / ruff config only
├── alembic.ini, alembic/ # migrations (hand-written, incl. triggers)
├── <pkg>/
│   ├── config.py         # Settings(finflow_common.settings.ServiceSettings)
│   ├── db.py             # engine, SessionLocal, Base, messaging = Messaging(Base, "<svc>-service")
│   ├── domain/           # pure domain logic (no I/O): entities, value objects, rules, state machines
│   ├── models.py         # SQLAlchemy ORM models
│   ├── repositories.py   # data access (repository pattern)
│   ├── services/         # application services (transactions, orchestration of domain + repos + outbox)
│   ├── api/              # routers (public.py, internal.py), schemas.py (pydantic), deps.py (DI)
│   ├── consumers.py      # Kafka handlers: (envelope, ctx) -> None
│   ├── worker.py         # `python -m <pkg>.worker` → consumers + outbox relay (finflow_common.worker.Worker)
│   └── main.py           # FastAPI app (`uvicorn <pkg>.main:app`)
└── tests/ (unit/, integration/, conftest.py)
```
Django service: `manage.py`, project package (`settings.py`, `urls.py`, `wsgi.py`), apps with
`models.py`, `services.py` (domain/application logic – views stay thin), `api/serializers.py`,
`api/views.py`, `consumers.py`, `management/commands/run_worker.py`, `migrations/`.

## 3. Runtime roles (`entrypoint.sh <role>`)
| Role | FastAPI | Django |
|---|---|---|
| `api` | `alembic upgrade head` then `uvicorn <pkg>.main:app --host 0.0.0.0 --port $PORT --workers ${WEB_CONCURRENCY:-2} --timeout-graceful-shutdown 20` | `python manage.py migrate --noinput` then `gunicorn <project>.wsgi:application -b 0.0.0.0:$PORT -w ${WEB_CONCURRENCY:-3} --graceful-timeout 20 --access-logfile -` |
| `worker` | `python -m <pkg>.worker` | `python manage.py run_worker` |
| `celery` | `celery -A <pkg>.celery_app worker -B -l info --concurrency 2` | `celery -A <project>.celery_app worker -B -l info --concurrency 2` |
| `migrate` | `alembic upgrade head` | `python manage.py migrate --noinput` |

Workers expose Prometheus metrics on `METRICS_PORT` (default 9100). APIs expose `/metrics`,
`/health/live`, `/health/ready`.

## 4. Dockerfile template (build context = repo root)
```dockerfile
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY libs/finflow-common /opt/finflow-common
COPY services/<svc>/requirements.txt /app/requirements.txt
RUN pip install "/opt/finflow-common[kafka,sqlalchemy,fastapi]" -r /app/requirements.txt   # or [kafka,django]
COPY services/<svc>/ /app/
RUN chmod +x /app/entrypoint.sh && useradd -u 10001 -m app && chown -R app /app
USER app
ENV PORT=<port>
EXPOSE <port>
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD curl -fsS http://localhost:${PORT}/health/live || exit 1
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["api"]
```

## 5. Environment variables
Common: `SERVICE_NAME`, `ENVIRONMENT`, `DATABASE_URL` (`postgresql+psycopg://…` for SQLAlchemy;
Django uses `dj-database-url` and accepts `postgresql://…` – strip `+psycopg` if present), `REDIS_URL`,
`KAFKA_BOOTSTRAP_SERVERS`, `JWKS_URL`, `JWT_ISSUER`, `JWT_AUDIENCE`, `INTERNAL_API_TOKEN`,
`CHAOS_ENABLED`, `LOG_LEVEL`, `LOG_FORMAT` (`json`|`console`), `OTEL_EXPORTER_OTLP_ENDPOINT`, `METRICS_PORT`, `PORT`.
Django: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`; map to `FINFLOW_JWKS_URL`,
`FINFLOW_JWT_PUBLIC_KEY` (optional, tests), `FINFLOW_JWT_ISSUER`, `FINFLOW_JWT_AUDIENCE`,
`FINFLOW_INTERNAL_API_TOKEN`, `FINFLOW_SERVICE_NAME` settings used by `finflow_common.drf_support`.
Service URLs: `IDENTITY_SERVICE_URL=http://identity:8801`, `ACCOUNT_SERVICE_URL=http://account:8802`,
`PAYMENT_SERVICE_URL=http://payment:8803`, `ORCHESTRATOR_SERVICE_URL=http://orchestrator:8804`,
`LEDGER_SERVICE_URL=http://ledger:8805`, `FRAUD_SERVICE_URL=http://fraud:8806`,
`NOTIFICATION_SERVICE_URL=http://notification:8807`, `REPORTING_SERVICE_URL=http://reporting:8808`.

## 6. Use the shared library (`libs/finflow-common`)
* Money: `finflow_common.money` (`parse_amount`, `PositiveAmount`, `MoneyAmount`, `CurrencyCode`, `format_amount`).
* Events: `finflow_common.events.new_event(event_type, payload, producer=, key=, correlation_id=, causation_id=)`;
  schemas/enums in `finflow_common.events.schemas` (`PaymentStatus`, `SagaStep`, `Role`, …, `system_cash_ref`,
  `ledger_reference`, `reversal_reference`, `reversal_operation_id`).
* Outbox/inbox (SQLAlchemy): `messaging = Messaging(Base, "<svc>-service")`; `messaging.add(session, env)`,
  `messaging.claim(session, consumer, env)`, `OutboxRelay(SessionLocal, messaging, KafkaProducer(...), chaos=Chaos(...))`, `messaging.stats(session)`.
* Outbox/inbox (Django): add `"finflow_common.outbox.django_app"` to `INSTALLED_APPS`; use
  `finflow_common.outbox.django_app.services.add_to_outbox / claim_event / outbox_stats / DjangoOutboxRelay`.
* Kafka: `finflow_common.messaging.producer.KafkaProducer`, `finflow_common.messaging.consumer.MessageProcessor`
  + `KafkaConsumerRunner`, errors `RetryableError` / `NonRetryableError`; tests use `InMemoryProducer`.
* Worker: `finflow_common.worker.Worker` + `consumer_loop`.
* Auth: FastAPI → `finflow_common.fastapi_support.principal_dependency(lambda: TokenVerifier(...))`,
  `require_roles`, `internal_token_dependency`; DRF → `finflow_common.drf_support.JWTPrincipalAuthentication`,
  `HasRole`, `principal_of`, `InternalTokenPermission`, `finflow_exception_handler`, `StandardPagination`,
  `CorrelationIdMiddleware`, `metrics_view`, `live_view`, `make_ready_view`.
* Errors: raise `finflow_common.errors.ApiError(ErrorCode.X, "message")`.
* Observability: `configure_logging(service)`, `configure_tracing(service)`, `instrument_fastapi(app)` /
  `instrument_django()`; `install_common(app, service, readiness_checks=..., chaos=...)` for FastAPI.
* Audit: `finflow_common.audit.audit_event(...)` → add to outbox in the same transaction.
* Chaos: `finflow_common.chaos.Chaos("<svc short name>")` – e.g. `Chaos("payment").active("crash_after_commit")`.
  Service short names for chaos keys: `gateway`, `identity`, `account`, `payment`, `orchestrator`, `ledger`,
  `fraud`, `notification`, `reporting`.
* Tests: `finflow_common.auth.testing.make_token(user_id, role)` + `generate_test_keypair()` (set the public
  key as `JWT_PUBLIC_KEY` / `FINFLOW_JWT_PUBLIC_KEY` in tests).

## 7. Handler pattern (idempotent consumer)
```python
def handle_reserve_funds(env: EventEnvelope, ctx: MessageContext) -> None:
    cmd = ReserveFundsCommand.model_validate(env.payload)
    with SessionLocal.begin() as session:          # one transaction
        if not messaging.claim(session, CONSUMER, env):
            return                                   # duplicate → already applied
        result = reservation_service.reserve(session, cmd)   # row locks + business rules
        messaging.add(session, new_event("funds.reserved", ..., causation_id=env.event_id,
                                         correlation_id=env.correlation_id, key=str(cmd.payment_id)))
```
Re-sent saga commands carry a **new** `event_id` with an identical payload, so the inbox alone does not
catch them: a participant must also be idempotent by its natural key (`operation_id`, `reference`,
`payment_id`) and re-emit the original outcome (as a new reply event) when the operation was already done.

## 8. Testing
* `pytest` per service: `cd services/<svc> && ../../.venv/bin/python -m pytest`.
* Real PostgreSQL for integration tests: admin URL `postgresql+psycopg://finflow:finflow@localhost:15432/finflow`
  (env `TEST_DB_ADMIN_URL`). Each service creates and drops its own databases named `test_<svc>*`.
  Django: `pytest-django` with `DATABASES` pointing at that server (test DB name `test_<svc>`).
* Kafka for optional integration tests: `localhost:19094` (marker `kafka`).
* Redis: `redis://localhost:16379/<n>` (use DB number = port − 8800, e.g. payment → 3).
* Hypothesis for property-based tests; coverage via `pytest-cov`.
* Never mock the database for transaction/locking tests.

## 9. Language / Dil
* Module docstrings and comments on critical financial logic in **English and Turkish**
  (`"""Reserve funds. / Fon rezerve et."""`). Other comments English.
* API error messages in English; stable `code` values allow the UI to translate.
* Every user-facing text in the frontend comes from `en` and `tr` locale files.
