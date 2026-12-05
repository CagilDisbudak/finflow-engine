import os

import pytest
from sqlalchemy import create_engine, text

TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")


@pytest.fixture(scope="session")
def pg_url():
    """Create a throwaway database on the dev PostgreSQL. / Geçici test veritabanı oluşturur."""
    name = "test_finflow_common"
    admin = create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)"))
            c.execute(text(f"CREATE DATABASE {name}"))
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"PostgreSQL not available: {exc}")
    yield TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    admin.dispose()
