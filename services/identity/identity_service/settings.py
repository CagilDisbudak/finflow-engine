"""Django settings – fully environment driven, no secrets in code.

Django ayarları – tamamen ortam değişkenlerinden okunur, kodda gizli bilgi bulunmaz.

Important variables / Önemli değişkenler:
``DJANGO_SECRET_KEY``, ``DJANGO_DEBUG``, ``DJANGO_ALLOWED_HOSTS``, ``DATABASE_URL``, ``REDIS_URL``,
``KAFKA_BOOTSTRAP_SERVERS``, ``JWT_PRIVATE_KEY`` / ``JWT_PRIVATE_KEY_PATH``, ``JWT_AUTOGENERATE_KEYS``,
``JWT_ISSUER``, ``JWT_AUDIENCE``, ``ACCESS_TOKEN_TTL_MINUTES``, ``REFRESH_TOKEN_TTL_DAYS``,
``INTERNAL_API_TOKEN``, ``CORS_ALLOWED_ORIGINS``, ``THROTTLE_*``, ``NUM_PROXIES``, ``LOG_LEVEL``, ``LOG_FORMAT``.
"""

from __future__ import annotations

import os
import secrets
import warnings
from datetime import timedelta
from importlib.util import find_spec
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from finflow_common.logging import configure_logging


def env_str(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw and raw.strip() else default


def env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


BASE_DIR = Path(__file__).resolve().parent.parent

SERVICE_NAME = env_str("SERVICE_NAME", "identity-service") or "identity-service"
ENVIRONMENT = env_str("ENVIRONMENT", "local")
DEBUG = env_bool("DJANGO_DEBUG", False)

# Security: the secret key must come from the environment outside of debug mode.
# Güvenlik: debug modu dışında gizli anahtar ortam değişkeninden gelmek zorundadır.
SECRET_KEY = env_str("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set (or DJANGO_DEBUG=true for local development)")
    SECRET_KEY = secrets.token_urlsafe(50)
    warnings.warn("DJANGO_SECRET_KEY not set: using an ephemeral key (debug only)", stacklevel=1)

ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],identity,identity-service")

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "rest_framework_simplejwt.token_blacklist",
    "django_filters",
    "drf_spectacular",
    "finflow_common.outbox.django_app",
    "users.apps.UsersConfig",
    "audit.apps.AuditConfig",
    "admin_settings.apps.AdminSettingsConfig",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "finflow_common.drf_support.CorrelationIdMiddleware",
    "identity_service.chaos.ChaosMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "identity_service.urls"
STATIC_URL = "/static/"  # no static files are served; required by Django's test live server
WSGI_APPLICATION = "identity_service.wsgi.application"
APPEND_SLASH = False

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

# ---------------------------------------------------------------------------------------------
# Database / Veritabanı
# ---------------------------------------------------------------------------------------------
_database_url = env_str("DATABASE_URL", "postgresql://finflow:finflow@localhost:15432/finflow_identity")
_database_url = _database_url.replace("postgresql+psycopg://", "postgresql://")
DATABASES = {
    "default": dj_database_url.parse(
        _database_url,
        conn_max_age=env_int("DB_CONN_MAX_AGE", 60),
        conn_health_checks=True,
    )
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------------------------
# Cache (throttling) – Redis DB 1 when REDIS_URL is set, otherwise per-process memory.
# Önbellek (hız sınırlama) – REDIS_URL varsa Redis, yoksa süreç içi bellek.
# ---------------------------------------------------------------------------------------------
REDIS_URL = env_str("REDIS_URL")
if REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": REDIS_URL,
            "KEY_PREFIX": "identity",
            "OPTIONS": {"socket_timeout": 0.5, "socket_connect_timeout": 0.5},
        }
    }
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "identity"}}

# ---------------------------------------------------------------------------------------------
# Authentication & passwords / Kimlik doğrulama ve parolalar
# ---------------------------------------------------------------------------------------------
AUTH_USER_MODEL = "users.User"

# PBKDF2 is the default hasher; Argon2 is added (for verification/upgrade) only when installed.
# Varsayılan PBKDF2; Argon2 yalnızca kuruluysa eklenir.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
]
if find_spec("argon2") is not None:  # pragma: no cover - depends on the environment
    PASSWORD_HASHERS.append("django.contrib.auth.hashers.Argon2PasswordHasher")

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
     "OPTIONS": {"user_attributes": ("email", "first_name", "last_name")}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "users.validators.PasswordPolicyValidator"},
]

# OIDC single sign-on (Authorization Code + PKCE; ADR-0012). The issuer is the URL the browser sees; server-side
# calls (discovery, token, JWKS) go to OIDC_INTERNAL_URL when it is set (e.g. http://dex:5556/dex in compose).
# OIDC tek oturum açma. Issuer tarayıcının gördüğü adres; sunucu çağrıları OIDC_INTERNAL_URL'e gider.
OIDC_ENABLED = env_bool("OIDC_ENABLED", False)
OIDC_PROVIDER_NAME = env_str("OIDC_PROVIDER_NAME", "SSO")
OIDC_ISSUER = env_str("OIDC_ISSUER", "").rstrip("/")
OIDC_INTERNAL_URL = env_str("OIDC_INTERNAL_URL", "").rstrip("/")
OIDC_CLIENT_ID = env_str("OIDC_CLIENT_ID", "")
OIDC_CLIENT_SECRET = env_str("OIDC_CLIENT_SECRET", "")
OIDC_SCOPES = env_str("OIDC_SCOPES", "openid email profile")
OIDC_REDIRECT_URIS = env_list("OIDC_REDIRECT_URIS", "http://localhost:5173/auth/callback")
# New users get CUSTOMER unless listed here ("email=ROLE,…"); existing users keep their role.
# Yeni kullanıcılar burada listelenmedikçe CUSTOMER olur; mevcut kullanıcıların rolü değişmez.
OIDC_ROLE_MAPPING = env_str("OIDC_ROLE_MAPPING", "")
OIDC_STATE_TTL_SECONDS = env_int("OIDC_STATE_TTL_SECONDS", 600)

# Login lockout policy (docs/api.md §1). / Giriş kilitleme politikası.
LOGIN_MAX_FAILURES = env_int("LOGIN_MAX_FAILURES", 5)
LOGIN_LOCKOUT_MINUTES = env_int("LOGIN_LOCKOUT_MINUTES", 15)

# ---------------------------------------------------------------------------------------------
# JWT (RS256) – SimpleJWT issues, finflow_common verifies.
# JWT (RS256) – SimpleJWT üretir, finflow_common doğrular.
# ---------------------------------------------------------------------------------------------
JWT_PRIVATE_KEY = os.getenv("JWT_PRIVATE_KEY", "")  # PEM (newlines may be escaped as \n)
JWT_PRIVATE_KEY_PATH = env_str("JWT_PRIVATE_KEY_PATH", "/keys/jwt_private.pem")
JWT_AUTOGENERATE_KEYS = env_bool("JWT_AUTOGENERATE_KEYS", False)
JWT_ISSUER = env_str("JWT_ISSUER", "finflow-identity")
JWT_AUDIENCE = env_str("JWT_AUDIENCE", "finflow-api")
JWT_LEEWAY_SECONDS = env_int("JWT_LEEWAY_SECONDS", 10)
ACCESS_TOKEN_TTL_MINUTES = env_int("ACCESS_TOKEN_TTL_MINUTES", 15)
REFRESH_TOKEN_TTL_DAYS = env_int("REFRESH_TOKEN_TTL_DAYS", 7)

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=ACCESS_TOKEN_TTL_MINUTES),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=REFRESH_TOKEN_TTL_DAYS),
    "ROTATE_REFRESH_TOKENS": True,
    "BLACKLIST_AFTER_ROTATION": True,
    "UPDATE_LAST_LOGIN": False,
    "ALGORITHM": "RS256",
    # Keys are loaded lazily by users.tokens (env/file/autogenerate); never placed in settings.
    # Anahtarlar users.tokens tarafından tembel yüklenir; ayarlara asla yazılmaz.
    "SIGNING_KEY": None,
    "VERIFYING_KEY": "",
    "AUDIENCE": JWT_AUDIENCE,
    "ISSUER": JWT_ISSUER,
    "LEEWAY": JWT_LEEWAY_SECONDS,
    "USER_ID_FIELD": "id",
    "USER_ID_CLAIM": "sub",
    "TOKEN_TYPE_CLAIM": "type",
    "JTI_CLAIM": "jti",
    "AUTH_HEADER_TYPES": ("Bearer",),
    "CHECK_REVOKE_TOKEN": False,
}

# finflow_common.drf_support settings. FINFLOW_JWT_PUBLIC_KEY is filled at startup with this service's
# own public key (users.apps.UsersConfig.ready) so tokens are verified locally without HTTP.
# Servis kendi açık anahtarıyla doğrular (HTTP çağrısı olmadan).
FINFLOW_SERVICE_NAME = SERVICE_NAME
FINFLOW_JWT_PUBLIC_KEY: str | None = None
FINFLOW_JWKS_URL = env_str("JWKS_URL", "http://localhost:8801/.well-known/jwks.json")
FINFLOW_JWT_ISSUER = JWT_ISSUER
FINFLOW_JWT_AUDIENCE = JWT_AUDIENCE
# Same placeholder default as finflow_common.settings.ServiceSettings; override in every real deployment.
FINFLOW_INTERNAL_API_TOKEN = env_str("INTERNAL_API_TOKEN", "change-me-internal-token")

# ---------------------------------------------------------------------------------------------
# DRF / OpenAPI
# ---------------------------------------------------------------------------------------------
THROTTLE_ENABLED = env_bool("THROTTLE_ENABLED", True)
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["finflow_common.drf_support.JWTPrincipalAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["finflow_common.drf_support.IsAuthenticatedPrincipal"],
    "EXCEPTION_HANDLER": "identity_service.exceptions.exception_handler",  # wraps finflow_exception_handler
    "DEFAULT_PAGINATION_CLASS": "finflow_common.drf_support.StandardPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_RATES": {
        "auth_login": env_str("THROTTLE_LOGIN_RATE", "20/min"),
        "auth_register": env_str("THROTTLE_REGISTER_RATE", "10/min"),
        "auth_refresh": env_str("THROTTLE_REFRESH_RATE", "60/min"),
    },
    # Number of trusted reverse proxies in front of the service (the gateway). Used for throttling
    # identity and audit IPs. / Servisin önündeki güvenilir vekil sayısı (gateway).
    "NUM_PROXIES": env_int("NUM_PROXIES", 1),
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "FinFlow Identity Service",
    "DESCRIPTION": "Registration, login, JWT (RS256) issuance, JWKS, user administration, audit log store and "
                   "admin settings. Educational simulation – no real money.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "SCHEMA_PATH_PREFIX": r"/api/v1",
    "ENUM_NAME_OVERRIDES": {
        "UserRoleEnum": "users.models.UserRole.choices",
        "StaffRoleEnum": "users.models.STAFF_ROLE_CHOICES",
    },
}

# ---------------------------------------------------------------------------------------------
# CORS / HTTP
# ---------------------------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = env_list("CORS_ALLOWED_ORIGINS", "http://localhost:5173")
CORS_ALLOW_HEADERS = ["accept", "authorization", "content-type", "x-correlation-id", "idempotency-key",
                      "accept-language"]
CORS_EXPOSE_HEADERS = ["X-Correlation-ID", "Retry-After"]
SECURE_CONTENT_TYPE_NOSNIFF = True
# TLS is terminated in front of the service (gateway / ingress); HSTS and redirects are opt-in.
# TLS servis önünde sonlandırılır; HSTS ve yönlendirme isteğe bağlıdır.
SECURE_HSTS_SECONDS = env_int("SECURE_HSTS_SECONDS", 0)
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", False)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SILENCED_SYSTEM_CHECKS = [
    "security.W002",  # X-Frame-Options: DENY is set by finflow_common's CorrelationIdMiddleware
    "security.W003",  # stateless bearer-token API: no cookies/sessions, so CSRF does not apply
]

# ---------------------------------------------------------------------------------------------
# Messaging / worker
# ---------------------------------------------------------------------------------------------
KAFKA_BOOTSTRAP_SERVERS = env_str("KAFKA_BOOTSTRAP_SERVERS", "localhost:19094")
KAFKA_MAX_RETRIES = env_int("KAFKA_MAX_RETRIES", 5)
CONSUMER_GROUP = "identity-service"
CHAOS_SERVICE_NAME = "identity"

# ---------------------------------------------------------------------------------------------
# I18N / time / logging
# ---------------------------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

LOGGING_CONFIG = None
configure_logging(SERVICE_NAME)
