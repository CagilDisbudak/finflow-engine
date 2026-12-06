"""Environment-driven Django settings for the account service.

Hesap servisi için ortam değişkenlerine dayalı Django ayarları. Secrets are never hard-coded for
production; the development defaults below only work against the local docker-compose stack.
Gizli bilgiler üretim için koda gömülmez; aşağıdaki varsayılanlar yalnızca yerel geliştirme içindir.
"""

from __future__ import annotations

import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value not in (None, "") else default


def django_database_url(url: str) -> str:
    """Strip the SQLAlchemy driver suffix (``postgresql+psycopg://``) for dj-database-url."""
    return url.replace("postgresql+psycopg://", "postgresql://", 1).replace("postgres+psycopg://", "postgres://", 1)


# --------------------------------------------------------------------------------------------- core
SERVICE_NAME = env("SERVICE_NAME", "account-service")
#: Legal entities a customer may open accounts in (ADR-0015); the first is the default.
#: Müşterinin hesap açabileceği grup şirketleri; ilki varsayılandır.
TENANTS = [t.strip() for t in (env("TENANTS", "finflow") or "finflow").split(",") if t.strip()]
ENVIRONMENT = env("ENVIRONMENT", "local")
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-account-service-secret-key-change-me")
DEBUG = env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = [h.strip() for h in (env("DJANGO_ALLOWED_HOSTS", "*") or "*").split(",") if h.strip()]

INSTALLED_APPS = [
    "rest_framework",
    "drf_spectacular",
    "django_filters",
    "finflow_common.outbox.django_app",
    "accounts.apps.AccountsConfig",
]

MIDDLEWARE = [
    "finflow_common.drf_support.CorrelationIdMiddleware",
    "account_service.middleware.ChaosMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "account_service.urls"
WSGI_APPLICATION = "account_service.wsgi.application"
APPEND_SLASH = False

TEMPLATES: list[dict] = []

DATABASES = {
    "default": dj_database_url.parse(
        django_database_url(env("DATABASE_URL", "postgresql://finflow:finflow@localhost:15432/finflow_account")),
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
        conn_health_checks=True,
    )
}
# Test databases must be named test_account* (shared PostgreSQL instance).
DATABASES["default"]["TEST"] = {"NAME": env("TEST_DATABASE_NAME", "test_account")}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = False
USE_TZ = True

# structlog is configured by finflow_common.logging.configure_logging (wsgi.py / run_worker).
LOGGING_CONFIG = None

# ---------------------------------------------------------------------------------------------- DRF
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
    "COERCE_DECIMAL_TO_STRING": True,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "FinFlow Account Service",
    "DESCRIPTION": (
        "Accounts, operational balances and fund reservations (educational simulation, no real money). / "
        "Hesaplar, operasyonel bakiyeler ve fon rezervasyonları (eğitim amaçlı simülasyon)."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "SERVE_AUTHENTICATION": [],
    "SERVE_PERMISSIONS": ["rest_framework.permissions.AllowAny"],
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "PREPROCESSING_HOOKS": ["accounts.api.schema.public_paths_only"],
}

# ---------------------------------------------------------------------- FinFlow shared-library keys
FINFLOW_SERVICE_NAME = SERVICE_NAME
FINFLOW_JWKS_URL = env("JWKS_URL", "http://localhost:8801/.well-known/jwks.json")
FINFLOW_JWT_PUBLIC_KEY = env("JWT_PUBLIC_KEY")  # optional (tests / offline demos)
FINFLOW_JWT_ISSUER = env("JWT_ISSUER", "finflow-identity")
FINFLOW_JWT_AUDIENCE = env("JWT_AUDIENCE", "finflow-api")
FINFLOW_INTERNAL_API_TOKEN = env("INTERNAL_API_TOKEN", "change-me-internal-token")

# ------------------------------------------------------------------------- messaging / infrastructure
CONSUMER_GROUP = "account-service"
REDIS_URL = env("REDIS_URL", "redis://localhost:16379/0")
KAFKA_BOOTSTRAP_SERVERS = env("KAFKA_BOOTSTRAP_SERVERS", "localhost:19094")
KAFKA_MAX_RETRIES = env_int("KAFKA_MAX_RETRIES", 5)
CHAOS_ENABLED = env_bool("CHAOS_ENABLED", False)
METRICS_PORT = env_int("METRICS_PORT", 9100)

# ------------------------------------------------------------------------------------ domain policy
#: Reservation lifetime when the command carries no ``expires_at``. / Varsayılan rezervasyon süresi.
RESERVATION_TTL_SECONDS = env_int("RESERVATION_TTL_SECONDS", 900)
#: Overdraft granted at account opening, per account type (only CHECKING may overdraw).
#: Hesap açılışında tanımlanan kredili mevduat limiti (yalnızca CHECKING eksiye düşebilir).
OVERDRAFT_LIMITS = {
    "CHECKING": env("CHECKING_OVERDRAFT_LIMIT", "0.00"),
    "SAVINGS": "0.00",
    "WALLET": "0.00",
}
#: Upper bound of the internal expired-reservations report. / Süresi dolmuş rezervasyon raporu üst sınırı.
EXPIRED_RESERVATIONS_MAX = env_int("EXPIRED_RESERVATIONS_MAX", 1000)
