"""Initial ledger schema: accounts, journal, outbox/inbox, invariant triggers, system cash accounts.

İlk defter şeması: hesaplar, yevmiye, outbox/inbox, değişmezlik tetikleyicileri, sistem kasa hesapları.

Invariants enforced in the database / Veritabanında uygulanan değişmezler:
* INV-1  – deferred constraint trigger ``check_entry_balanced()``: at COMMIT every entry has ≥ 2 lines and
  Σdebits = Σcredits per currency. / Ertelenmiş kısıt tetikleyicisi: COMMIT anında her kayıt ≥ 2 satırlı
  ve para birimi başına dengelidir.
* INV-3  – ``forbid_mutation()``: journal tables are append-only (no UPDATE / DELETE / TRUNCATE).
  / Yevmiye tabloları yalnızca eklemeye açıktır.
* INV-4  – ``UNIQUE(reference)``; INV-5 – ``UNIQUE(reverses_entry_id)``.
* INV-12 – ``CHECK (allow_negative OR balance >= 0)``; amounts ``CHECK (amount > 0)``.

Revision ID: 0001
Revises:
Create Date: 2026-12-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MONEY = sa.Numeric(20, 4)
TS = sa.DateTime(timezone=True)

FORBID_MUTATION_FN = r"""
CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- INV-3: journal tables are append-only; corrections are new REVERSAL entries.
    -- INV-3: yevmiye tabloları yalnızca eklemeye açıktır; düzeltmeler yeni REVERSAL kayıtlarıdır.
    RAISE EXCEPTION 'INV-3 violation: % is append-only, % is not allowed', TG_TABLE_NAME, TG_OP
        USING ERRCODE = 'restrict_violation',
              HINT = 'Post a compensating REVERSAL entry instead / Bunun yerine telafi edici ters kayıt oluşturun';
END;
$$;
"""

CHECK_ENTRY_BALANCED_FN = r"""
CREATE OR REPLACE FUNCTION check_entry_balanced() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_entry_id    uuid;
    v_line_count  integer;
    v_bad         record;
BEGIN
    -- Runs at COMMIT (DEFERRABLE INITIALLY DEFERRED), when all lines of the entry exist.
    -- COMMIT anında çalışır; o anda kaydın tüm satırları mevcuttur.
    IF TG_TABLE_NAME = 'journal_entries' THEN
        v_entry_id := NEW.id;
    ELSE
        v_entry_id := NEW.entry_id;
    END IF;

    SELECT count(*) INTO v_line_count FROM journal_lines WHERE entry_id = v_entry_id;
    IF v_line_count < 2 THEN
        RAISE EXCEPTION 'INV-1 violation: journal entry % has % line(s), at least 2 are required',
            v_entry_id, v_line_count
            USING ERRCODE = 'check_violation';
    END IF;

    IF EXISTS (
        SELECT 1 FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id
         WHERE l.entry_id = v_entry_id AND l.currency <> e.currency
    ) THEN
        RAISE EXCEPTION 'INV-1 violation: journal entry % has lines in a currency other than the entry currency',
            v_entry_id
            USING ERRCODE = 'check_violation';
    END IF;

    -- Σdebits = Σcredits per currency / para birimi başına Σborç = Σalacak
    SELECT currency,
           sum(CASE WHEN direction = 'DEBIT'  THEN amount ELSE 0 END) AS debits,
           sum(CASE WHEN direction = 'CREDIT' THEN amount ELSE 0 END) AS credits
      INTO v_bad
      FROM journal_lines
     WHERE entry_id = v_entry_id
     GROUP BY currency
    HAVING sum(CASE WHEN direction = 'DEBIT'  THEN amount ELSE 0 END)
        <> sum(CASE WHEN direction = 'CREDIT' THEN amount ELSE 0 END)
     LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'INV-1 violation: journal entry % is unbalanced in %: debits % <> credits %',
            v_entry_id, v_bad.currency, v_bad.debits, v_bad.credits
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NULL;
END;
$$;
"""

PROTECT_ACCOUNT_IDENTITY_FN = r"""
CREATE OR REPLACE FUNCTION protect_ledger_account_identity() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    -- Only balance/version/updated_at/allow_negative may change. / Yalnızca bakiye alanları değişebilir.
    IF NEW.id <> OLD.id OR NEW.account_ref <> OLD.account_ref OR NEW.currency <> OLD.currency
       OR NEW.normal_side <> OLD.normal_side OR NEW.account_class <> OLD.account_class
       OR NEW.customer_id IS DISTINCT FROM OLD.customer_id THEN
        RAISE EXCEPTION 'ledger account % identity columns are immutable', OLD.account_ref
            USING ERRCODE = 'restrict_violation';
    END IF;
    RETURN NEW;
END;
$$;
"""


def upgrade() -> None:
    op.create_table(
        "ledger_accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_ref", sa.String(64), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("account_class", sa.String(16), nullable=False),
        sa.Column("normal_side", sa.String(6), nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("allow_negative", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("balance", MONEY, nullable=False, server_default=sa.text("0")),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ledger_accounts")),
        sa.UniqueConstraint("account_ref", name=op.f("uq_ledger_accounts_account_ref")),
        sa.CheckConstraint("account_class IN ('LIABILITY', 'ASSET')", name=op.f("ck_ledger_accounts_account_class")),
        sa.CheckConstraint("normal_side IN ('DEBIT', 'CREDIT')", name=op.f("ck_ledger_accounts_normal_side")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_ledger_accounts_currency_format")),
        sa.CheckConstraint("allow_negative OR balance >= 0", name=op.f("ck_ledger_accounts_non_negative_balance")),
    )
    op.create_index(op.f("ix_ledger_accounts_customer_id"), "ledger_accounts", ["customer_id"])

    op.create_table(
        "journal_entries",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(100), nullable=False),
        sa.Column("entry_type", sa.String(16), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=True),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("description", sa.String(500), nullable=True),
        sa.Column("reverses_entry_id", sa.Uuid(), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("posted_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journal_entries")),
        sa.UniqueConstraint("reference", name=op.f("uq_journal_entries_reference")),
        sa.UniqueConstraint("reverses_entry_id", name=op.f("uq_journal_entries_reverses_entry_id")),
        sa.ForeignKeyConstraint(["reverses_entry_id"], ["journal_entries.id"],
                                name=op.f("fk_journal_entries_reverses_entry_id_journal_entries")),
        sa.CheckConstraint("entry_type IN ('TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND', 'REVERSAL')",
                           name=op.f("ck_journal_entries_entry_type")),
        sa.CheckConstraint("(entry_type = 'REVERSAL') = (reverses_entry_id IS NOT NULL)",
                           name=op.f("ck_journal_entries_reversal_link")),
        sa.CheckConstraint("reverses_entry_id IS NULL OR reverses_entry_id <> id",
                           name=op.f("ck_journal_entries_not_self_reversal")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_journal_entries_currency_format")),
    )
    op.create_index(op.f("ix_journal_entries_payment_id"), "journal_entries", ["payment_id"])
    op.create_index(op.f("ix_journal_entries_posted_at"), "journal_entries", ["posted_at"])
    op.create_index("ix_journal_entries_entry_type_posted_at", "journal_entries", ["entry_type", "posted_at"])
    op.create_index("ix_journal_entries_currency_posted_at", "journal_entries", ["currency", "posted_at"])

    op.create_table(
        "journal_lines",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("entry_id", sa.Uuid(), nullable=False),
        sa.Column("ledger_account_id", sa.Uuid(), nullable=False),
        sa.Column("direction", sa.String(6), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        sa.Column("line_no", sa.Integer(), nullable=False),
        sa.Column("balance_after", MONEY, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_journal_lines")),
        sa.ForeignKeyConstraint(["entry_id"], ["journal_entries.id"],
                                name=op.f("fk_journal_lines_entry_id_journal_entries")),
        sa.ForeignKeyConstraint(["ledger_account_id"], ["ledger_accounts.id"],
                                name=op.f("fk_journal_lines_ledger_account_id_ledger_accounts")),
        sa.UniqueConstraint("entry_id", "line_no", name="uq_journal_lines_entry_id_line_no"),
        sa.CheckConstraint("direction IN ('DEBIT', 'CREDIT')", name=op.f("ck_journal_lines_direction")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_journal_lines_amount_positive")),
        sa.CheckConstraint("line_no >= 1", name=op.f("ck_journal_lines_line_no_positive")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_journal_lines_currency_format")),
    )
    op.create_index(op.f("ix_journal_lines_entry_id"), "journal_lines", ["entry_id"])
    op.create_index("ix_journal_lines_ledger_account_id_entry_id", "journal_lines", ["ledger_account_id", "entry_id"])

    # Shared messaging tables (ARCHITECTURE §9.1), identical to finflow_common.outbox.sqlalchemy models.
    # Ortak mesajlaşma tabloları, finflow_common modelleriyle birebir aynı.
    op.create_table(
        "outbox_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("message_key", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("headers", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("available_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_messages")),
        sa.UniqueConstraint("event_id", name=op.f("uq_outbox_messages_event_id")),
        sa.CheckConstraint("status IN ('PENDING', 'PUBLISHED', 'FAILED')", name="ck_outbox_messages_status"),
    )
    op.create_index(op.f("ix_outbox_messages_event_type"), "outbox_messages", ["event_type"])
    op.create_index("ix_outbox_pending", "outbox_messages", ["available_at", "id"],
                    postgresql_where=sa.text("status = 'PENDING'"))

    op.create_table(
        "processed_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("consumer", sa.String(100), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("processed_at", TS, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processed_events")),
    )
    # INV-10: an event is applied at most once per consumer. / Olay tüketici başına en fazla bir kez uygulanır.
    op.create_index("uq_processed_consumer_event", "processed_events", ["consumer", "event_id"], unique=True)

    # ---------------------------------------------------------------- triggers / tetikleyiciler
    op.execute(FORBID_MUTATION_FN)
    for table in ("journal_entries", "journal_lines"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_forbid_mutation BEFORE UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION forbid_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_forbid_truncate BEFORE TRUNCATE ON {table} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION forbid_mutation()"
        )

    op.execute(CHECK_ENTRY_BALANCED_FN)
    for table in ("journal_entries", "journal_lines"):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER trg_{table}_balanced AFTER INSERT ON {table} "
            f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_entry_balanced()"
        )

    op.execute(PROTECT_ACCOUNT_IDENTITY_FN)
    op.execute(
        "CREATE TRIGGER trg_ledger_accounts_protect_identity BEFORE UPDATE ON ledger_accounts "
        "FOR EACH ROW EXECUTE FUNCTION protect_ledger_account_identity()"
    )

    # ------------------------------------------------- seed system cash accounts / sistem kasa hesapları
    # SYSTEM:CASH:<CUR> is the simulated external cash asset (DEBIT-normal, may go negative).
    # SYSTEM:CASH:<CUR> simüle edilmiş dış kasa varlığıdır (borç yönlü, negatife düşebilir).
    op.execute(
        """
        INSERT INTO ledger_accounts (id, account_ref, customer_id, account_class, normal_side, currency,
                                     allow_negative, balance, version)
        SELECT gen_random_uuid(), 'SYSTEM:CASH:' || c, NULL, 'ASSET', 'DEBIT', c, true, 0, 0
          FROM unnest(ARRAY['USD', 'EUR', 'GBP', 'TRY']) AS c
        ON CONFLICT (account_ref) DO NOTHING
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_ledger_accounts_protect_identity ON ledger_accounts")
    for table in ("journal_lines", "journal_entries"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_balanced ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_forbid_truncate ON {table}")
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_forbid_mutation ON {table}")
    op.execute("DROP FUNCTION IF EXISTS protect_ledger_account_identity()")
    op.execute("DROP FUNCTION IF EXISTS check_entry_balanced()")
    op.execute("DROP FUNCTION IF EXISTS forbid_mutation()")
    op.drop_index("uq_processed_consumer_event", table_name="processed_events")
    op.drop_table("processed_events")
    op.drop_index("ix_outbox_pending", table_name="outbox_messages")
    op.drop_index(op.f("ix_outbox_messages_event_type"), table_name="outbox_messages")
    op.drop_table("outbox_messages")
    op.drop_table("journal_lines")
    op.drop_table("journal_entries")
    op.drop_table("ledger_accounts")
