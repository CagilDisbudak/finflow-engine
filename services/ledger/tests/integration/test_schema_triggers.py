"""Database-level invariants created by the Alembic migration (real PostgreSQL).

Alembic migration'ı ile oluşturulan veritabanı düzeyi değişmezler (gerçek PostgreSQL).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from alembic import command
from ledger_service.db import Base
from ledger_service.models import JournalEntry, LedgerAccount
from tests.conftest import alembic_config, create_database, drop_database


def _raw_entry(conn, *, lines, currency="USD", entry_type="TRANSFER"):
    """Insert an entry + lines with raw SQL, bypassing the service. / Servisi atlayarak ham SQL ile ekler."""
    entry_id = uuid.uuid4()
    conn.execute(
        text("INSERT INTO journal_entries (id, reference, entry_type, currency) VALUES (:id, :ref, :t, :c)"),
        {"id": entry_id, "ref": f"RAW-{entry_id}", "t": entry_type, "c": currency},
    )
    for no, (account_id, direction, amount, line_currency) in enumerate(lines, start=1):
        conn.execute(
            text(
                "INSERT INTO journal_lines (entry_id, ledger_account_id, direction, amount, currency, line_no, "
                "balance_after) VALUES (:e, :a, :d, :amt, :c, :n, 0)"
            ),
            {"e": entry_id, "a": account_id, "d": direction, "amt": Decimal(amount), "c": line_currency, "n": no},
        )
    return entry_id


@pytest.fixture
def two_accounts(ledger, session_factory):
    a, _ = ledger.open_account(overdraft=Decimal("1"))  # allow_negative so balances never block raw inserts
    b, _ = ledger.open_account(overdraft=Decimal("1"))
    with session_factory() as s:
        ids = {r.account_ref: r.id for r in s.execute(select(LedgerAccount).where(
            LedgerAccount.account_ref.in_([a, b]))).scalars()}
    return ids[a], ids[b]


def test_system_cash_accounts_seeded(session_factory):
    with session_factory() as s:
        rows = s.execute(select(LedgerAccount).where(LedgerAccount.account_ref.like("SYSTEM:CASH:%"))).scalars().all()
    by_ref = {r.account_ref: r for r in rows}
    assert set(by_ref) == {"SYSTEM:CASH:USD", "SYSTEM:CASH:EUR", "SYSTEM:CASH:GBP", "SYSTEM:CASH:TRY"}
    for ref, row in by_ref.items():
        assert (row.account_class, row.normal_side, row.allow_negative, row.customer_id) == (
            "ASSET", "DEBIT", True, None)
        assert row.currency == ref.rsplit(":", 1)[1]


def test_unbalanced_entry_rejected_by_deferred_trigger(migrated_database, two_accounts):
    """INV-1 at the database level: raw SQL bypassing the service is rejected at COMMIT."""
    a, b = two_accounts
    engine = create_engine(migrated_database)
    try:
        conn = engine.connect()
        trans = conn.begin()
        _raw_entry(conn, lines=[(a, "DEBIT", "10.00", "USD"), (b, "CREDIT", "9.00", "USD")])
        # Statements succeed – the check is deferred to COMMIT. / Kontrol COMMIT anına ertelenir.
        with pytest.raises(IntegrityError, match="unbalanced"):
            trans.commit()
        conn.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("lines_factory", "message"),
    [
        (lambda a, b: [], "at least 2"),
        (lambda a, b: [(a, "DEBIT", "10.00", "USD")], "at least 2"),
        (lambda a, b: [(a, "DEBIT", "5.00", "USD"), (b, "CREDIT", "5.00", "EUR")], "currency"),
        (lambda a, b: [(a, "DEBIT", "5.00", "USD"), (b, "DEBIT", "5.00", "USD")], "unbalanced"),
    ],
)
def test_invalid_raw_entries_rejected_at_commit(migrated_database, two_accounts, lines_factory, message):
    a, b = two_accounts
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(IntegrityError, match=message), engine.begin() as conn:
            _raw_entry(conn, lines=lines_factory(a, b))
    finally:
        engine.dispose()


def test_balanced_raw_entry_commits(migrated_database, two_accounts):
    a, b = two_accounts
    engine = create_engine(migrated_database)
    try:
        with engine.begin() as conn:
            entry_id = _raw_entry(conn, lines=[(a, "DEBIT", "3.00", "USD"), (b, "CREDIT", "1.00", "USD"),
                                               (b, "CREDIT", "2.00", "USD")])
        with engine.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM journal_lines WHERE entry_id = :e"),
                                {"e": entry_id}).scalar() == 3
    finally:
        engine.dispose()


def test_set_constraints_immediate_fails_fast(migrated_database, two_accounts):
    a, _ = two_accounts
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(IntegrityError, match="at least 2"), engine.begin() as conn:
            _raw_entry(conn, lines=[(a, "DEBIT", "1.00", "USD")])
            conn.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    finally:
        engine.dispose()


def test_adding_a_line_to_an_existing_entry_is_rejected(migrated_database, ledger, two_accounts):
    a, _ = two_accounts
    acct, _ = ledger.open_account()
    posted = ledger.deposit(acct, "10.00")
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(IntegrityError, match="unbalanced"), engine.begin() as conn:
            conn.execute(
                text("INSERT INTO journal_lines (entry_id, ledger_account_id, direction, amount, currency, line_no, "
                     "balance_after) VALUES (:e, :a, 'DEBIT', 1, 'USD', 99, 0)"),
                {"e": posted.entry_id, "a": a},
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE journal_entries SET description = 'tampered' WHERE id = :e",
        "DELETE FROM journal_entries WHERE id = :e",
        "UPDATE journal_lines SET amount = amount + 1 WHERE entry_id = :e",
        "DELETE FROM journal_lines WHERE entry_id = :e",
        "TRUNCATE journal_lines, journal_entries",
    ],
)
def test_journal_tables_are_append_only(migrated_database, ledger, statement):
    """INV-3: UPDATE / DELETE / TRUNCATE on journal tables raise. / Yevmiye tabloları değiştirilemez."""
    acct, _ = ledger.open_account()
    posted = ledger.deposit(acct, "10.00")
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(DBAPIError, match="append-only"), engine.begin() as conn:
            conn.execute(text(statement), {"e": posted.entry_id})
        with engine.connect() as conn:  # nothing changed / hiçbir şey değişmedi
            assert conn.execute(text("SELECT count(*) FROM journal_lines WHERE entry_id = :e"),
                                {"e": posted.entry_id}).scalar() == 2
    finally:
        engine.dispose()


def test_orm_update_of_entry_is_rejected(session_factory, ledger):
    acct, _ = ledger.open_account()
    posted = ledger.deposit(acct, "10.00")
    with pytest.raises(DBAPIError, match="append-only"), session_factory.begin() as s:
        s.get(JournalEntry, posted.entry_id).description = "tampered"


def test_non_negative_check_constraint(migrated_database, ledger):
    acct, _ = ledger.open_account()
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(IntegrityError, match="non_negative_balance"), engine.begin() as conn:
            conn.execute(text("UPDATE ledger_accounts SET balance = -1 WHERE account_ref = :r"), {"r": acct})
    finally:
        engine.dispose()


def test_amount_positive_and_unique_constraints(migrated_database, ledger, two_accounts):
    a, b = two_accounts
    acct, _ = ledger.open_account()
    posted = ledger.deposit(acct, "10.00")
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(IntegrityError, match="amount_positive"), engine.begin() as conn:
            _raw_entry(conn, lines=[(a, "DEBIT", "0", "USD"), (b, "CREDIT", "0", "USD")])
        with pytest.raises(IntegrityError, match="uq_journal_entries_reference"), engine.begin() as conn:
            conn.execute(text("INSERT INTO journal_entries (id, reference, entry_type, currency) "
                              "VALUES (:id, :ref, 'TRANSFER', 'USD')"), {"id": uuid.uuid4(), "ref": posted.reference})
        with pytest.raises(IntegrityError, match="reversal_link"), engine.begin() as conn:
            conn.execute(text("INSERT INTO journal_entries (id, reference, entry_type, currency) "
                              "VALUES (:id, :ref, 'REVERSAL', 'USD')"),
                         {"id": uuid.uuid4(), "ref": f"X-{uuid.uuid4()}"})
    finally:
        engine.dispose()


def test_ledger_account_identity_is_immutable(migrated_database, ledger):
    acct, _ = ledger.open_account()
    engine = create_engine(migrated_database)
    try:
        with pytest.raises(DBAPIError, match="immutable"), engine.begin() as conn:
            conn.execute(text("UPDATE ledger_accounts SET currency = 'EUR' WHERE account_ref = :r"), {"r": acct})
    finally:
        engine.dispose()


def test_models_match_migration(migrated_database):
    """The ORM metadata and the hand-written migration describe the same schema. / Model = migration."""
    engine = create_engine(migrated_database)
    try:
        with engine.connect() as conn:
            diffs = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    finally:
        engine.dispose()
    # The migration adds a CHECK on outbox status that the shared model does not declare; CHECK
    # constraints are not compared by autogenerate anyway.
    assert diffs == []


def test_migration_downgrade_and_upgrade_roundtrip():
    name = "test_ledger_migrations"
    url = create_database(name)
    try:
        cfg = alembic_config(url)
        command.upgrade(cfg, "head")
        engine = create_engine(url)
        try:
            tables = set(inspect(engine).get_table_names())
            assert {"ledger_accounts", "journal_entries", "journal_lines", "outbox_messages",
                    "processed_events"} <= tables
            command.downgrade(cfg, "base")
            assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
            command.upgrade(cfg, "head")
            with engine.connect() as conn:
                # 4 SYSTEM:CASH + 4 SYSTEM:FX + 4 SYSTEM:FX_REVENUE + FX_REVAL:USD + FX_PNL:USD
                assert conn.execute(text("SELECT count(*) FROM ledger_accounts")).scalar() == 14
                triggers = set(conn.execute(text(
                    "SELECT tgname FROM pg_trigger WHERE NOT tgisinternal")).scalars())
            assert {"trg_journal_entries_forbid_mutation", "trg_journal_lines_forbid_mutation",
                    "trg_journal_entries_balanced", "trg_journal_lines_balanced"} <= triggers
        finally:
            engine.dispose()
    finally:
        drop_database(name)
