"""Test environment: must run before any ``payment_service`` import (settings and engine read env vars).

Test ortamı: ``payment_service`` içe aktarılmadan önce çalışmalıdır (ayarlar ortam değişkenlerini okur).
"""

from __future__ import annotations

import os

from finflow_common.auth.testing import generate_test_keypair

TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
TEST_DB_NAME = os.getenv("TEST_PAYMENT_DB_NAME", "test_payment")
TEST_DATABASE_URL = TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB_NAME}"
TEST_REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:16379/3")
INTERNAL_TOKEN = "test-internal-token-payment"

_PRIVATE_KEY, _PUBLIC_KEY = generate_test_keypair()

os.environ.update(
    {
        "DATABASE_URL": TEST_DATABASE_URL,
        "REDIS_URL": TEST_REDIS_URL,
        "JWT_PUBLIC_KEY": _PUBLIC_KEY,
        "INTERNAL_API_TOKEN": INTERNAL_TOKEN,
        # No Account Service in tests unless a test injects a mock client. / Testlerde hesap servisi yok.
        "ACCOUNT_SERVICE_URL": "",
        "IDEMPOTENCY_CACHE_ENABLED": "false",
        "CHAOS_ENABLED": "false",
        "LOG_LEVEL": "WARNING",
        "LOG_FORMAT": "console",
        "DB_POOL_SIZE": "20",
        "DB_MAX_OVERFLOW": "40",
    }
)
