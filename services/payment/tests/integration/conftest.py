"""Integration fixtures: a throwaway ``test_payment`` database migrated with Alembic (real PostgreSQL).

Entegrasyon fikstürleri: Alembic ile göç edilmiş geçici ``test_payment`` veritabanı (gerçek PostgreSQL).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from tests.conftest import TEST_DATABASE_URL, TEST_DB_ADMIN_URL, TEST_DB_NAME
from tests.integration.support import FakeOrchestrator

SERVICE_DIR = Path(__file__).resolve().parents[2]
TABLES = ("payments, payment_status_history, idempotency_keys, account_directory, outbox_messages, processed_events, "
          "fx_quotes")


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    admin = create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
    except OperationalError as exc:  # pragma: no cover - environment without PostgreSQL
        pytest.skip(f"PostgreSQL not available: {exc}")
    cfg = Config(str(SERVICE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(cfg, "head")
    yield TEST_DATABASE_URL
    from payment_service.db import engine

    engine.dispose()
    with admin.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
    admin.dispose()


@pytest.fixture(autouse=True)
def clean_tables(database: str) -> None:
    """TRUNCATE (row triggers do not fire, so the append-only history can be reset between tests)."""
    from payment_service.db import engine

    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        # fx_rates is seeded by the migration – reset instead of truncating. / Kurlar sıfırlanır, silinmez.
        conn.execute(text("UPDATE fx_rates SET mid_per_usd = CASE currency WHEN 'USD' THEN 1 WHEN 'EUR' THEN 0.92 "
                          "WHEN 'GBP' THEN 0.79 WHEN 'TRY' THEN 34.5 END, updated_by = 'seed'"))


@pytest.fixture
def app_factory() -> Callable[..., FastAPI]:
    from payment_service.main import create_app

    def _make(**overrides: Any) -> FastAPI:
        overrides.setdefault("chaos", None)
        overrides.setdefault("cache", None)
        overrides.setdefault("account_client", None)
        return create_app(**overrides)

    return _make


@pytest.fixture
def client(app_factory: Callable[..., FastAPI]) -> TestClient:
    return TestClient(app_factory())


@pytest.fixture
def orchestrator() -> FakeOrchestrator:
    return FakeOrchestrator()
