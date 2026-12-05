"""Shared fixtures: a throwaway PostgreSQL database migrated with Alembic. / Ortak test fikstürleri.

The database ``test_orchestrator`` is created on the shared dev server (``TEST_DB_ADMIN_URL``) and dropped at
the end of the session; integration tests truncate all tables before running.
``test_orchestrator`` veritabanı paylaşılan sunucuda oluşturulur ve oturum sonunda silinir.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from alembic import command

TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
SERVICE_DIR = Path(__file__).resolve().parents[1]
TABLES = ("saga_steps", "sagas", "outbox_messages", "processed_events")


def database_url_for(name: str) -> str:
    return TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"


def recreate_database(name: str) -> str:
    assert name.startswith("test_orchestrator"), "only test_orchestrator* databases may be created"
    admin = create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        admin.dispose()
    return database_url_for(name)


def drop_database(name: str) -> None:
    admin = create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def alembic_config(url: str) -> Config:
    cfg = Config(str(SERVICE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_DIR / "alembic"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    name = "test_orchestrator"
    try:
        url = recreate_database(name)
    except Exception as exc:  # noqa: BLE001 - no database server → skip DB tests
        pytest.skip(f"PostgreSQL not available: {exc}")
    command.upgrade(alembic_config(url), "head")
    yield url
    drop_database(name)


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    eng = create_engine(database_url, pool_size=20, max_overflow=10)
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(engine, expire_on_commit=False)


def truncate_all(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))


@pytest.fixture
def db(engine: Engine, session_factory: sessionmaker[Session]) -> sessionmaker[Session]:
    """Clean database for one test. / Tek test için temiz veritabanı."""
    truncate_all(engine)
    return session_factory
