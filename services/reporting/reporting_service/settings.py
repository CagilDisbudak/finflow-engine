"""Django settings for the Reporting & Reconciliation service (env-driven).

Raporlama ve Mutabakat servisi için Django ayarları (ortam değişkenlerinden okunur).
Educational simulation – never processes real money. / Eğitim amaçlı simülasyon – gerçek para işlemez.
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

import dj_database_url

from finflow_common.logging import configure_logging


def env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def normalize_db_url(url: str) -> str:
    """Strip SQLAlchemy driver suffixes (``+psycopg``) for dj-database-url."""
    for suffix in ("+psycopg2", "+psycopg"):
        url = url.replace(f"postgresql{suffix}://", "postgresql://").replace(f"postgres{suffix}://", "postgresql://")
    return url


BASE_DIR = Path(__file__).resolve().parent.parent

SERVICE_NAME = env("SERVICE_NAME", "reporting-service")
SERVICE_SHORT_NAME = "reporting"
CONSUMER_GROUP = "reporting-service"
ENVIRONMENT = env("ENVIRONMENT", "local")

DEBUG = env_bool("DJANGO_DEBUG", False)
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-reporting-secret-key-change-me")
ALLOWED_HOSTS = [h.strip() for h in (env("DJANGO_ALLOWED_HOSTS", "*") or "*").split(",") if h.strip()]

INSTALLED_APPS = [
    "rest_framework",
    "django_filters",
    "drf_spectacular",
    "finflow_common.outbox.django_app",
    "events",
    "projections",
    "reports",
    "reconciliation",
]

MIDDLEWARE = [
    "finflow_common.drf_support.CorrelationIdMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "reporting_service.urls"
WSGI_APPLICATION = "reporting_service.wsgi.application"
APPEND_SLASH = False

DATABASES = {
    "default": dj_database_url.parse(
        normalize_db_url(env("DATABASE_URL", "postgresql://finflow:finflow@localhost:15432/finflow_reporting")),
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
        conn_health_checks=True,
    )
}
DATABASES["default"]["TEST"] = {"NAME": "test_reporting"}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REDIS_URL = env("REDIS_URL", "redis://localhost:16379/8")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": "reporting",
        "TIMEOUT": 300,
    }
}

LANGUAGE_CODE = "en"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

# --------------------------------------------------------------------------------------------------
# DRF / OpenAPI
# --------------------------------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["finflow_common.drf_support.JWTPrincipalAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["finflow_common.drf_support.IsAuthenticatedPrincipal"],
    "DEFAULT_PAGINATION_CLASS": "finflow_common.drf_support.StandardPagination",
    "PAGE_SIZE": 20,
    "EXCEPTION_HANDLER": "finflow_common.drf_support.finflow_exception_handler",
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
    # ``?format=csv|pdf`` is handled by the report views, not DRF content negotiation.
    # ``?format=csv|pdf`` DRF içerik pazarlığı tarafından değil, rapor görünümleri tarafından işlenir.
    "URL_FORMAT_OVERRIDE": None,
    "COERCE_DECIMAL_TO_STRING": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "FinFlow Reporting & Reconciliation Service",
    "DESCRIPTION": (
        "Reports, CSV/PDF export, dashboard metrics, reconciliation and Kafka event explorer. "
        "Educational simulation – no real money. / Raporlar, mutabakat ve olay gezgini. "
        "Eğitim amaçlı simülasyon – gerçek para yoktur."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_AUTHENTICATION": [],
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": "/api/v1",
    "ENUM_NAME_OVERRIDES": {
        "ReconciliationReportStatusEnum": "reconciliation.models.ReconciliationReport.Status",
        "DiscrepancyStatusEnum": "reconciliation.models.Discrepancy.Status",
    },
}

# --------------------------------------------------------------------------------------------------
# finflow_common.drf_support settings
# --------------------------------------------------------------------------------------------------
FINFLOW_SERVICE_NAME = SERVICE_NAME
FINFLOW_JWKS_URL = env("JWKS_URL", "http://localhost:8801/.well-known/jwks.json")
FINFLOW_JWT_PUBLIC_KEY = env("JWT_PUBLIC_KEY")
FINFLOW_JWT_ISSUER = env("JWT_ISSUER", "finflow-identity")
FINFLOW_JWT_AUDIENCE = env("JWT_AUDIENCE", "finflow-api")
FINFLOW_INTERNAL_API_TOKEN = env("INTERNAL_API_TOKEN", "change-me-internal-token")

# --------------------------------------------------------------------------------------------------
# Kafka
# --------------------------------------------------------------------------------------------------
KAFKA_BOOTSTRAP_SERVERS = env("KAFKA_BOOTSTRAP_SERVERS", "localhost:19094")
KAFKA_MAX_RETRIES = env_int("KAFKA_MAX_RETRIES", 5)
# Projection messages handled per database transaction (1 = one transaction per message).
# Veritabanı işlemi başına işlenen projeksiyon mesajı (1 = mesaj başına bir işlem).
CONSUMER_BATCH_SIZE = env_int("CONSUMER_BATCH_SIZE", 200)
KAFKA_LAG_CACHE_SECONDS = env_int("KAFKA_LAG_CACHE_SECONDS", 10)
KAFKA_LAG_TIMEOUT_SECONDS = float(env("KAFKA_LAG_TIMEOUT_SECONDS", "2.0") or 2.0)
CHAOS_ENABLED = env_bool("CHAOS_ENABLED", False)

# --------------------------------------------------------------------------------------------------
# Other services (internal read APIs only) / Diğer servisler (yalnızca iç okuma API'leri)
# --------------------------------------------------------------------------------------------------
IDENTITY_SERVICE_URL = env("IDENTITY_SERVICE_URL", "http://localhost:8801")
ACCOUNT_SERVICE_URL = env("ACCOUNT_SERVICE_URL", "http://localhost:8802")
PAYMENT_SERVICE_URL = env("PAYMENT_SERVICE_URL", "http://localhost:8803")
ORCHESTRATOR_SERVICE_URL = env("ORCHESTRATOR_SERVICE_URL", "http://localhost:8804")
LEDGER_SERVICE_URL = env("LEDGER_SERVICE_URL", "http://localhost:8805")
FRAUD_SERVICE_URL = env("FRAUD_SERVICE_URL", "http://localhost:8806")
NOTIFICATION_SERVICE_URL = env("NOTIFICATION_SERVICE_URL", "http://localhost:8807")
INTERNAL_HTTP_TIMEOUT_SECONDS = float(env("INTERNAL_HTTP_TIMEOUT_SECONDS", "5.0") or 5.0)
ACTIVE_SAGAS_CACHE_SECONDS = env_int("ACTIVE_SAGAS_CACHE_SECONDS", 5)

# --------------------------------------------------------------------------------------------------
# Reconciliation / Mutabakat
# --------------------------------------------------------------------------------------------------
RECONCILIATION_INTERVAL_SECONDS = env_int("RECONCILIATION_INTERVAL_SECONDS", 300)
RECONCILIATION_INFLIGHT_GRACE_SECONDS = env_int("RECONCILIATION_INFLIGHT_GRACE_SECONDS", 60)
RECONCILIATION_PENDING_THRESHOLD_SECONDS = env_int("RECONCILIATION_PENDING_THRESHOLD_SECONDS", 300)
RECONCILIATION_OUTBOX_MAX_AGE_SECONDS = env_int("RECONCILIATION_OUTBOX_MAX_AGE_SECONDS", 60)
RECONCILIATION_COMPLETED_LOOKBACK_SECONDS = env_int("RECONCILIATION_COMPLETED_LOOKBACK_SECONDS", 7 * 24 * 3600)
RECONCILIATION_PAGE_SIZE = env_int("RECONCILIATION_PAGE_SIZE", 100)

# --------------------------------------------------------------------------------------------------
# Reports / Raporlar
# --------------------------------------------------------------------------------------------------
EVENT_LOG_RETENTION_DAYS = env_int("EVENT_LOG_RETENTION_DAYS", 14)
DAILY_SUMMARY_REFRESH_SECONDS = env_int("DAILY_SUMMARY_REFRESH_SECONDS", 300)
DAILY_SUMMARY_REFRESH_DAYS = env_int("DAILY_SUMMARY_REFRESH_DAYS", 3)
REPORT_EXPORT_MAX_ROWS = env_int("REPORT_EXPORT_MAX_ROWS", 10000)
REPORT_PDF_MAX_ROWS = env_int("REPORT_PDF_MAX_ROWS", 2000)
STATEMENT_MAX_LINES = env_int("STATEMENT_MAX_LINES", 5000)
REPORT_PDF_FONT_PATH = env("REPORT_PDF_FONT_PATH")

# --------------------------------------------------------------------------------------------------
# Celery (worker + beat) / Celery (işçi + zamanlayıcı)
# --------------------------------------------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = env("CELERY_RESULT_BACKEND", None)
CELERY_TASK_IGNORE_RESULT = True
CELERY_TIMEZONE = "UTC"
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BEAT_SCHEDULE = {
    "reconciliation-run": {
        "task": "reconciliation.tasks.run_reconciliation",
        "schedule": timedelta(seconds=RECONCILIATION_INTERVAL_SECONDS),
        "options": {"expires": max(RECONCILIATION_INTERVAL_SECONDS - 5, 30)},
    },
    "daily-summary-refresh": {
        "task": "reports.tasks.refresh_daily_summaries",
        "schedule": timedelta(seconds=DAILY_SUMMARY_REFRESH_SECONDS),
        "options": {"expires": max(DAILY_SUMMARY_REFRESH_SECONDS - 5, 30)},
    },
    "event-log-retention-purge": {
        "task": "events.tasks.purge_event_log",
        "schedule": timedelta(hours=1),
    },
}

# --------------------------------------------------------------------------------------------------
# Logging (structlog JSON via finflow_common) / Loglama
# --------------------------------------------------------------------------------------------------
LOGGING_CONFIG = None
configure_logging(SERVICE_NAME, level=env("LOG_LEVEL", "INFO"))
