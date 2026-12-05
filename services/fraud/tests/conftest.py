"""Shared test fixtures: a throwaway PostgreSQL database migrated with Alembic, tokens, helpers.

Ortak test fikstürleri: Alembic ile göç ettirilmiş geçici PostgreSQL veritabanı, token'lar, yardımcılar.

Environment variables must be set **before** ``fraud_service`` is imported (settings are cached).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from finflow_common.auth.testing import generate_test_keypair, make_token
from finflow_common.events.schemas import Role

TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
TEST_DB_NAME = os.getenv("FRAUD_TEST_DB_NAME", "test_fraud")
TEST_DB_URL = TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB_NAME}"

os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["JWT_PUBLIC_KEY"] = generate_test_keypair()[1]
os.environ["CHAOS_ENABLED"] = "false"
os.environ["FRAUD_LLM_PROVIDER"] = "none"
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token"
os.environ.setdefault("LOG_FORMAT", "console")

SERVICE_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session", autouse=True)
def model_artifact() -> None:
    """Train the shipped model if the artifact is missing (as the Dockerfile does). / Model yoksa eğitir."""
    from fraud_service.config import get_settings
    from fraud_service.ml.model import artifact_paths

    settings = get_settings()
    model_path, _ = artifact_paths(settings.fraud_model_dir, settings.fraud_model_version)
    if not model_path.exists():
        from fraud_service.ml.train import save_model, train_model

        save_model(train_model(), settings.fraud_model_dir)


@pytest.fixture(scope="session")
def database() -> str:
    """Create ``test_fraud`` and run ``alembic upgrade head``. / Test veritabanını oluşturur ve göç ettirir."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text

    admin = create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    except Exception as exc:  # pragma: no cover - infrastructure missing
        pytest.skip(f"PostgreSQL not available: {exc}")
    cfg = Config(str(SERVICE_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_ROOT / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    yield TEST_DB_URL
    from fraud_service.db import engine

    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
    admin.dispose()


TABLES = (
    "customer_profiles", "account_profiles", "payment_observations", "known_beneficiaries",
    "fraud_alerts", "fraud_assessments", "model_versions", "outbox_messages", "processed_events",
)


@pytest.fixture()
def db(database):
    """Clean tables and reset settings before each test. / Her testten önce tabloları temizler."""
    from sqlalchemy import text

    from fraud_service.db import engine

    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
        conn.execute(text(
            "UPDATE fraud_settings SET medium_threshold=30, high_threshold=60, critical_threshold=85, "
            "large_amount=5000.00, large_amount_ratio=5.0, velocity_window_minutes=10, velocity_max_count=5, "
            "new_account_days=7, zscore_threshold=3.0, min_history=5, failed_attempts_threshold=3, "
            "unusual_daily_multiplier=3.0, unusual_hour_min_history=10, llm_enabled=false, updated_by=NULL"
        ))
    yield


class FakeRedis:
    """Minimal Redis stand-in for :class:`finflow_common.chaos.Chaos`. / Chaos için sahte Redis."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str) -> str | None:
        return self.values.get(key)


@pytest.fixture()
def fake_redis() -> FakeRedis:
    return FakeRedis()


def token_for(role: Role | str, user_id: uuid.UUID | None = None) -> str:
    return make_token(user_id or uuid.uuid4(), role)


def auth(role: Role | str, user_id: uuid.UUID | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_for(role, user_id)}"}
