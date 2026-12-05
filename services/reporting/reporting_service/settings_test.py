"""Test settings: real PostgreSQL (``test_reporting``), local-memory cache, static JWT key.

Test ayarları: gerçek PostgreSQL (``test_reporting``), bellek içi önbellek, sabit JWT anahtarı.
"""

from __future__ import annotations

import os

os.environ.setdefault("LOG_FORMAT", "console")
os.environ.setdefault("LOG_LEVEL", "WARNING")

import dj_database_url  # noqa: E402

from finflow_common.auth.testing import generate_test_keypair  # noqa: E402

from reporting_service.settings import *  # noqa: E402,F403
from reporting_service.settings import normalize_db_url  # noqa: E402

_ADMIN_URL = normalize_db_url(
    os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
)
DATABASES = {"default": dj_database_url.parse(_ADMIN_URL, conn_max_age=0)}
DATABASES["default"]["TEST"] = {"NAME": "test_reporting"}

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "reporting-tests"}}

FINFLOW_JWT_PUBLIC_KEY = generate_test_keypair()[1]
FINFLOW_INTERNAL_API_TOKEN = "test-internal-token"

CELERY_BROKER_URL = "memory://"
CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True

KAFKA_LAG_CACHE_SECONDS = 10
