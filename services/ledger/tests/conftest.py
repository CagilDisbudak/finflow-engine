"""Test fixtures: a throwaway PostgreSQL database migrated with Alembic (so triggers are real).

Test fikstürleri: Alembic ile migrate edilen geçici PostgreSQL veritabanı (tetikleyiciler gerçektir).

Journal tables are append-only (even TRUNCATE is forbidden), so tests never clean up: each test uses fresh
UUID-based account refs and references, and global invariants hold across the whole database anyway.
Yevmiye tabloları yalnızca eklemeye açıktır; testler her seferinde yeni UUID tabanlı referanslar kullanır.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from finflow_common.auth.testing import generate_test_keypair

SERVICE_DIR = Path(__file__).resolve().parents[1]
TEST_DB_ADMIN_URL = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")
TEST_DB_NAME = os.getenv("LEDGER_TEST_DB", "test_ledger")
TEST_DB_URL = TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DB_NAME}"
INTERNAL_TOKEN = "test-internal-token"

# Configure the service before any ledger_service import. / Servis içe aktarılmadan önce ayarlanır.
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["JWT_PUBLIC_KEY"] = generate_test_keypair()[1]
os.environ["INTERNAL_API_TOKEN"] = INTERNAL_TOKEN
os.environ["CHAOS_ENABLED"] = "false"
os.environ["DB_POOL_SIZE"] = "5"
os.environ["DB_MAX_OVERFLOW"] = "45"
os.environ.setdefault("LOG_LEVEL", "WARNING")
os.environ.setdefault("LOG_FORMAT", "console")


def _admin_engine():
    from sqlalchemy import create_engine

    return create_engine(TEST_DB_ADMIN_URL, isolation_level="AUTOCOMMIT")


def create_database(name: str) -> str:
    from sqlalchemy import text

    assert name.startswith("test_ledger"), "tests may only create test_ledger* databases"
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            conn.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        admin.dispose()
    return TEST_DB_ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"


def drop_database(name: str) -> None:
    from sqlalchemy import text

    assert name.startswith("test_ledger")
    admin = _admin_engine()
    try:
        with admin.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        admin.dispose()


def alembic_config(url: str):
    from alembic.config import Config

    cfg = Config(str(SERVICE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVICE_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture(scope="session", autouse=True)
def migrated_database() -> Iterator[str]:
    """Create ``test_ledger`` and run ``alembic upgrade head``. / Test veritabanını oluşturur ve migrate eder."""
    from alembic import command

    try:
        url = create_database(TEST_DB_NAME)
    except Exception as exc:  # noqa: BLE001  # pragma: no cover - environment without PostgreSQL
        pytest.skip(f"PostgreSQL not available: {exc}")
    command.upgrade(alembic_config(url), "head")
    from ledger_service import db

    db.configure_engine(url)
    yield url
    db.engine.dispose()
    drop_database(TEST_DB_NAME)


@pytest.fixture
def session_factory(migrated_database):
    from ledger_service.db import SessionLocal

    return SessionLocal


# ------------------------------------------------------------------------------------- helpers
class LedgerFixtures:
    """Small helpers to arrange ledger state through the real posting service."""

    def __init__(self, session_factory) -> None:
        self.session_factory = session_factory

    def open_account(self, currency: str = "USD", *, customer_id: uuid.UUID | None = None,
                     overdraft: Decimal = Decimal("0")) -> tuple[str, uuid.UUID]:
        from ledger_service.services.accounts import open_customer_account

        account_id = uuid.uuid4()
        customer_id = customer_id or uuid.uuid4()
        with self.session_factory.begin() as s:
            open_customer_account(s, account_id=account_id, customer_id=customer_id, currency=currency,
                                  overdraft_limit=overdraft)
        return str(account_id), customer_id

    def post(self, entry_type: str, lines: list[tuple[str, str, str]], *, currency: str = "USD",
             reference: str | None = None, payment_id: uuid.UUID | None = None):
        from ledger_service.domain.posting import EntrySpec, LineSpec
        from ledger_service.services.posting import post_entry

        spec = EntrySpec(
            reference=reference or f"T-{uuid.uuid4()}",
            entry_type=entry_type,
            currency=currency,
            lines=tuple(LineSpec(ref, direction, Decimal(amount)) for ref, direction, amount in lines),
            payment_id=payment_id or uuid.uuid4(),
        )
        with self.session_factory.begin() as s:
            return post_entry(s, spec)

    def deposit(self, account_ref: str, amount: str, currency: str = "USD", **kw):
        cash = f"SYSTEM:CASH:{currency}"
        return self.post("DEPOSIT", [(cash, "DEBIT", amount), (account_ref, "CREDIT", amount)],
                         currency=currency, **kw)

    def withdraw(self, account_ref: str, amount: str, currency: str = "USD", **kw):
        cash = f"SYSTEM:CASH:{currency}"
        return self.post("WITHDRAWAL", [(account_ref, "DEBIT", amount), (cash, "CREDIT", amount)],
                         currency=currency, **kw)

    def transfer(self, src: str, dst: str, amount: str, currency: str = "USD", **kw):
        return self.post("TRANSFER", [(src, "DEBIT", amount), (dst, "CREDIT", amount)], currency=currency, **kw)

    def balance(self, account_ref: str) -> Decimal:
        from ledger_service.repositories import LedgerRepository

        with self.session_factory() as s:
            account = LedgerRepository(s).get_account(account_ref)
            assert account is not None
            return account.balance


@pytest.fixture
def ledger(session_factory) -> LedgerFixtures:
    return LedgerFixtures(session_factory)
