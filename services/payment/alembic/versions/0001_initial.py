"""Initial payment schema: payments, append-only status history, idempotency keys, account directory, outbox/inbox.

İlk ödeme şeması: ödemeler, yalnızca eklenebilir durum geçmişi, idempotency anahtarları, hesap dizini,
outbox/inbox.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
MONEY = sa.Numeric(20, 4)

PAYMENT_TYPES = "'TRANSFER', 'WALLET_TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND'"
PAYMENT_STATUSES = ("'CREATED', 'VALIDATING', 'FRAUD_CHECK', 'FUNDS_RESERVED', 'PROCESSING', 'COMPLETED', "
                    "'FAILED', 'REVERSING', 'REVERSED', 'CANCELLED'")
PAYMENT_ACCOUNTS_CHECK = (
    "(payment_type IN ('TRANSFER', 'WALLET_TRANSFER', 'REFUND') AND source_account_id IS NOT NULL "
    "AND destination_account_id IS NOT NULL AND source_account_id <> destination_account_id) "
    "OR (payment_type = 'DEPOSIT' AND source_account_id IS NULL AND destination_account_id IS NOT NULL) "
    "OR (payment_type = 'WITHDRAWAL' AND source_account_id IS NOT NULL AND destination_account_id IS NULL)"
)


def upgrade() -> None:
    # ------------------------------------------------------------------ payments
    op.create_table(
        "payments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_type", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("initiator_id", sa.Uuid(), nullable=False),
        sa.Column("source_account_id", sa.Uuid(), nullable=True),
        sa.Column("destination_account_id", sa.Uuid(), nullable=True),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("description", sa.String(255), nullable=True),
        sa.Column("scheduled_for", TZ, nullable=True),
        sa.Column("dispatched_at", TZ, nullable=True),
        sa.Column("original_payment_id", sa.Uuid(), nullable=True),
        sa.Column("refunded_amount", MONEY, nullable=False, server_default=sa.text("0")),
        sa.Column("cancellation_requested", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("ledger_reference", sa.String(100), nullable=True),
        sa.Column("failure_code", sa.String(64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.String(64), nullable=True),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("completed_at", TZ, nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["original_payment_id"], ["payments.id"], name="fk_payments_original_payment"),
        sa.CheckConstraint(f"payment_type IN ({PAYMENT_TYPES})", name="ck_payments_payment_type"),
        sa.CheckConstraint(f"status IN ({PAYMENT_STATUSES})", name="ck_payments_status"),
        sa.CheckConstraint("amount > 0 AND amount <= 1000000000", name="ck_payments_amount_range"),
        # INV-13: Σ refunds ≤ original amount, enforced by the database too. / Veritabanı da zorlar.
        sa.CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount", name="ck_payments_refunded_amount"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_payments_currency"),
        sa.CheckConstraint(PAYMENT_ACCOUNTS_CHECK, name="ck_payments_accounts"),
        sa.CheckConstraint("(payment_type = 'REFUND') = (original_payment_id IS NOT NULL)",
                           name="ck_payments_refund_original"),
    )
    for column in ("status", "initiator_id", "source_account_id", "destination_account_id", "scheduled_for",
                   "original_payment_id", "created_at", "completed_at"):
        op.create_index(f"ix_payments_{column}", "payments", [column])
    op.create_index("ix_payments_scheduled_due", "payments", ["scheduled_for"],
                    postgresql_where=sa.text("status = 'CREATED' AND dispatched_at IS NULL"))

    # ------------------------------------------------------------------ status history (append-only)
    op.create_table(
        "payment_status_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("from_status", sa.String(20), nullable=True),
        sa.Column("to_status", sa.String(20), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("saga_step", sa.String(40), nullable=True),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], name="fk_payment_status_history_payment"),
    )
    op.create_index("ix_payment_status_history_payment_id", "payment_status_history", ["payment_id"])
    # History rows can never be changed or removed (audit trail). / Geçmiş kayıtları değiştirilemez/silinemez.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION payment_status_history_forbid_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'payment_status_history is append-only: % is not allowed', TG_OP
                USING ERRCODE = 'restrict_violation';
        END;
        $$;
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_payment_status_history_append_only
        BEFORE UPDATE OR DELETE ON payment_status_history
        FOR EACH ROW EXECUTE FUNCTION payment_status_history_forbid_mutation();
        """
    )

    # ------------------------------------------------------------------ idempotency keys (INV-8)
    op.create_table(
        "idempotency_keys",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("client_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(100), nullable=False),
        sa.Column("key", sa.String(128), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(), nullable=True),
        sa.Column("resource_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", TZ, nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "operation", "key", name="uq_idempotency_client_operation_key"),
        sa.CheckConstraint("char_length(request_fingerprint) = 64", name="ck_idempotency_fingerprint"),
    )
    op.create_index("ix_idempotency_keys_expires_at", "idempotency_keys", ["expires_at"])

    # ------------------------------------------------------------------ account directory projection
    op.create_table(
        "account_directory",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("account_number", sa.String(34), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("account_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("status_changed_at", TZ, nullable=True),
        sa.Column("source", sa.String(8), nullable=False, server_default=sa.text("'EVENT'")),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("account_id"),
        sa.UniqueConstraint("account_number", name="uq_account_directory_account_number"),
        sa.CheckConstraint("status IN ('ACTIVE', 'FROZEN', 'CLOSED')", name="ck_account_directory_status"),
        sa.CheckConstraint("account_type IN ('CHECKING', 'SAVINGS', 'WALLET')", name="ck_account_directory_type"),
        sa.CheckConstraint("source IN ('EVENT', 'API')", name="ck_account_directory_source"),
    )
    op.create_index("ix_account_directory_customer_id", "account_directory", ["customer_id"])

    # ------------------------------------------------------------------ shared messaging tables (§9.1)
    op.create_table(
        "outbox_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("message_key", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("headers", postgresql.JSONB(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("available_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", TZ, nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id"),
    )
    op.create_index("ix_outbox_messages_event_type", "outbox_messages", ["event_type"])
    op.create_index("ix_outbox_pending", "outbox_messages", ["available_at", "id"],
                    postgresql_where=sa.text("status = 'PENDING'"))

    op.create_table(
        "processed_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("consumer", sa.String(100), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("processed_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("uq_processed_consumer_event", "processed_events", ["consumer", "event_id"], unique=True)


def downgrade() -> None:
    op.drop_table("processed_events")
    op.drop_table("outbox_messages")
    op.drop_table("account_directory")
    op.drop_table("idempotency_keys")
    op.execute("DROP TRIGGER IF EXISTS trg_payment_status_history_append_only ON payment_status_history")
    op.execute("DROP FUNCTION IF EXISTS payment_status_history_forbid_mutation()")
    op.drop_table("payment_status_history")
    op.drop_table("payments")
