"""Test settings: real PostgreSQL (``test_identity``), throw-away RSA key, in-memory cache.

Test ayarları: gerçek PostgreSQL (``test_identity``), geçici RSA anahtarı, bellek içi önbellek.
"""

from __future__ import annotations

import atexit
import os
import shutil
import tempfile

_KEY_DIR = tempfile.mkdtemp(prefix="finflow-identity-test-keys-")
atexit.register(shutil.rmtree, _KEY_DIR, True)

os.environ.setdefault("DJANGO_SECRET_KEY", "test-only-insecure-secret-key-do-not-use-in-production")
os.environ.setdefault("DJANGO_DEBUG", "false")
os.environ.setdefault(
    "DATABASE_URL",
    os.getenv("TEST_DB_ADMIN_URL", "postgresql://finflow:finflow@localhost:15432/finflow").rsplit("/", 1)[0]
    + "/finflow_identity",
)
os.environ["JWT_PRIVATE_KEY"] = ""
os.environ["JWT_PRIVATE_KEY_PATH"] = os.path.join(_KEY_DIR, "jwt_private.pem")
os.environ["JWT_AUTOGENERATE_KEYS"] = "true"
os.environ["REDIS_URL"] = ""
os.environ.setdefault("LOG_FORMAT", "console")
os.environ.setdefault("LOG_LEVEL", "WARNING")
os.environ.setdefault("INTERNAL_API_TOKEN", "test-internal-token")
os.environ.setdefault("NUM_PROXIES", "1")

from identity_service.settings import *  # noqa: E402,F403
from identity_service.settings import DATABASES  # noqa: E402

DATABASES["default"]["TEST"] = {"NAME": "test_identity"}
DATABASES["default"]["CONN_MAX_AGE"] = 0
ALLOWED_HOSTS = ["testserver", "localhost", "127.0.0.1"]

# Same algorithm (pbkdf2_sha256), far fewer iterations: keeps the suite fast.
# Aynı algoritma, daha az iterasyon: testleri hızlı tutar.
PASSWORD_HASHERS = ["tests.hashers.FastPBKDF2PasswordHasher"]
