"""Hand-written Alembic migration matches the ORM models and is reversible.

Elle yazılmış Alembic göçü ORM modelleriyle eşleşir ve geri alınabilir.
"""

from __future__ import annotations

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, text

from alembic import command
from orchestrator_service import models  # noqa: F401
from orchestrator_service.db import Base
from tests.conftest import alembic_config, drop_database, recreate_database

DB = "test_orchestrator_migrations"


@pytest.fixture(scope="module")
def migration_url():
    try:
        url = recreate_database(DB)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL not available: {exc}")
    yield url
    drop_database(DB)


def test_upgrade_matches_models_and_downgrade_is_clean(migration_url):
    cfg = alembic_config(migration_url)
    command.upgrade(cfg, "head")
    engine = create_engine(migration_url)
    try:
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
            assert diff == [], diff
            tables = set(inspect(conn).get_table_names())
            assert {"sagas", "saga_steps", "outbox_messages", "processed_events"} <= tables
            uniques = {u["name"] for u in inspect(conn).get_unique_constraints("sagas")}
            assert "uq_sagas_payment_id_saga_type" in uniques  # INV-9
            index = conn.execute(text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_sagas_retry_due'"))
            assert "WHERE" in index.scalar_one()
        command.downgrade(cfg, "base")
        with engine.connect() as conn:
            assert set(inspect(conn).get_table_names()) <= {"alembic_version"}
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
