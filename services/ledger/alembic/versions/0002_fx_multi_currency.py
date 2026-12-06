"""Cross-currency entries: per-line currency, INCOME account class, FX system accounts, revaluation runs.

Dövizli kayıtlar: satır başına para birimi, INCOME hesap sınıfı, FX sistem hesapları, değerleme çalıştırmaları.

* INV-1 now reads "Σdebits = Σcredits **per currency**" (unchanged check) and every line must be in the currency of
  its own ledger account (replaces "every line in the entry currency"; strictly stronger per line).
* ``SYSTEM:FX:<CUR>`` – bank FX position per currency (ASSET, debit-normal, may be negative).
* ``SYSTEM:FX_REVENUE:<CUR>`` – spread revenue (INCOME, credit-normal).
* ``SYSTEM:FX_REVAL:USD`` / ``SYSTEM:FX_PNL:USD`` – base-currency revaluation pair (unrealised gain/loss).
"""

from __future__ import annotations

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

CHECK_ENTRY_BALANCED_FN = r"""
CREATE OR REPLACE FUNCTION check_entry_balanced() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    v_entry_id    uuid;
    v_line_count  integer;
    v_bad         record;
BEGIN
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

    -- Every line is in the currency of its own ledger account. / Her satır kendi hesabının para birimindedir.
    IF EXISTS (
        SELECT 1 FROM journal_lines l JOIN ledger_accounts a ON a.id = l.ledger_account_id
         WHERE l.entry_id = v_entry_id AND l.currency <> a.currency
    ) THEN
        RAISE EXCEPTION 'INV-1 violation: journal entry % has a line whose currency differs from its account',
            v_entry_id
            USING ERRCODE = 'check_violation';
    END IF;

    -- The entry currency must appear on at least one line. / Kaydın para birimi en az bir satırda bulunmalı.
    IF NOT EXISTS (
        SELECT 1 FROM journal_lines l JOIN journal_entries e ON e.id = l.entry_id
         WHERE l.entry_id = v_entry_id AND l.currency = e.currency
    ) THEN
        RAISE EXCEPTION 'INV-1 violation: journal entry % has no line in its own currency', v_entry_id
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


def upgrade() -> None:
    op.execute(CHECK_ENTRY_BALANCED_FN)
    op.execute("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS ck_ledger_accounts_account_class")
    op.execute("ALTER TABLE ledger_accounts ADD CONSTRAINT ck_ledger_accounts_account_class "
               "CHECK (account_class IN ('LIABILITY', 'ASSET', 'INCOME'))")
    op.execute("ALTER TABLE journal_entries DROP CONSTRAINT IF EXISTS ck_journal_entries_entry_type")
    op.execute("ALTER TABLE journal_entries ADD CONSTRAINT ck_journal_entries_entry_type CHECK (entry_type IN "
               "('TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND', 'REVERSAL', 'FX_REVALUATION'))")
    op.execute(
        """
        INSERT INTO ledger_accounts (id, account_ref, customer_id, account_class, normal_side, currency,
                                     allow_negative, balance, version)
        SELECT gen_random_uuid(), 'SYSTEM:FX:' || c, NULL::uuid, 'ASSET', 'DEBIT', c, true, 0, 0
          FROM unnest(ARRAY['USD', 'EUR', 'GBP', 'TRY']) AS c
        UNION ALL
        SELECT gen_random_uuid(), 'SYSTEM:FX_REVENUE:' || c, NULL, 'INCOME', 'CREDIT', c, true, 0, 0
          FROM unnest(ARRAY['USD', 'EUR', 'GBP', 'TRY']) AS c
        UNION ALL
        SELECT gen_random_uuid(), 'SYSTEM:FX_REVAL:USD', NULL, 'ASSET', 'DEBIT', 'USD', true, 0, 0
        UNION ALL
        SELECT gen_random_uuid(), 'SYSTEM:FX_PNL:USD', NULL, 'INCOME', 'CREDIT', 'USD', true, 0, 0
        ON CONFLICT (account_ref) DO NOTHING
        """
    )
    op.execute(
        """
        CREATE TABLE fx_revaluation_runs (
            id uuid NOT NULL,
            reference varchar(100) NOT NULL,
            run_at timestamptz NOT NULL DEFAULT now(),
            rates jsonb NOT NULL,
            positions jsonb NOT NULL,
            net_position_base numeric(20,4) NOT NULL,
            previously_booked numeric(20,4) NOT NULL,
            delta numeric(20,4) NOT NULL,
            entry_id uuid NULL,
            triggered_by varchar(64) NOT NULL,
            CONSTRAINT pk_fx_revaluation_runs PRIMARY KEY (id),
            CONSTRAINT uq_fx_revaluation_runs_reference UNIQUE (reference)
        )
        """
    )
    # Audit trail: append-only like the journal (entry_id points to the FX_REVALUATION entry, no FK so the
    # journal's TRUNCATE guard stays the only error). / Denetim kaydı: yevmiye gibi yalnızca eklenir.
    op.execute("CREATE TRIGGER trg_fx_revaluation_runs_forbid_mutation BEFORE UPDATE OR DELETE ON "
               "fx_revaluation_runs FOR EACH ROW EXECUTE FUNCTION forbid_mutation()")


def downgrade() -> None:
    # Only possible before any FX entry was posted (journal tables are append-only by design).
    # Yalnızca hiç FX kaydı yapılmamışsa mümkündür (yevmiye tabloları yalnızca eklemeye açıktır).
    op.execute("DROP TABLE IF EXISTS fx_revaluation_runs")
    op.execute("DELETE FROM ledger_accounts a WHERE a.account_ref LIKE 'SYSTEM:FX%' "
               "AND NOT EXISTS (SELECT 1 FROM journal_lines l WHERE l.ledger_account_id = a.id)")
    op.execute("ALTER TABLE journal_entries DROP CONSTRAINT IF EXISTS ck_journal_entries_entry_type")
    op.execute("ALTER TABLE journal_entries ADD CONSTRAINT ck_journal_entries_entry_type CHECK (entry_type IN "
               "('TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND', 'REVERSAL'))")
    op.execute("ALTER TABLE ledger_accounts DROP CONSTRAINT IF EXISTS ck_ledger_accounts_account_class")
    op.execute("ALTER TABLE ledger_accounts ADD CONSTRAINT ck_ledger_accounts_account_class "
               "CHECK (account_class IN ('LIABILITY', 'ASSET'))")
