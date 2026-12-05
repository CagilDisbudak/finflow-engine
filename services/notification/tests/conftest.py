"""Shared test fixtures: a throwaway PostgreSQL database migrated with Alembic, tokens, helpers.

Ortak test fikstürleri: Alembic ile göç ettirilmiş geçici PostgreSQL veritabanı, token'lar, yardımcılar.

Environment variables must be set **before** ``notification_service`` is imported (settings are cached).
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

from finflow_common.auth.testing import generate_test_keypair, make_token
from finflow_common.events.schemas import Role

TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
TEST_DB_NAME = os.getenv("NOTIFICATION_TEST_DB_NAME", "test_notification")
TEST_DB_URL = TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB_NAME}"

os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["JWT_PUBLIC_KEY"] = generate_test_keypair()[1]
os.environ["CHAOS_ENABLED"] = "false"
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token"
os.environ.setdefault("LOG_FORMAT", "console")

SERVICE_ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database() -> str:
    """Create ``test_notification`` and run ``alembic upgrade head``. / Test veritabanını oluşturur ve göç ettirir."""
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
    from notification_service.db import engine

    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
    admin.dispose()


TABLES = ("notifications", "outbox_messages", "processed_events")


@pytest.fixture()
def db(database):
    """Clean tables before each test. / Her testten önce tabloları temizler."""
    from sqlalchemy import text

    from notification_service.db import engine

    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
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


def auth(role: Role | str = Role.CUSTOMER, user_id: uuid.UUID | None = None) -> dict[str, str]:
    return {"Authorization": f"Bearer {token_for(role, user_id)}"}
