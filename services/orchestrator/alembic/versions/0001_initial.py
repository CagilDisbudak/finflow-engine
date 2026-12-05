"""Initial orchestrator schema: sagas, saga_steps, outbox_messages, processed_events.

İlk orkestratör şeması: sagas, saga_steps, outbox_messages, processed_events.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SAGA_STATUSES = ("RUNNING", "AWAITING_REVIEW", "COMPENSATING", "COMPLETED", "FAILED", "CANCELLED", "STUCK")
SAGA_TYPES = ("TRANSFER", "DEPOSIT", "WITHDRAWAL", "REVERSAL")
PAYMENT_TYPES = ("TRANSFER", "WALLET_TRANSFER", "DEPOSIT", "WITHDRAWAL", "REFUND")
STEP_STATUSES = ("STARTED", "SUCCEEDED", "FAILED", "COMPENSATED", "RETRIED", "IGNORED", "REJECTED", "CANCELLED",
                 "STUCK")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    op.create_table(
        "sagas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("saga_type", sa.String(length=20), nullable=False),
        sa.Column("payment_type", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("current_step", sa.String(length=40), nullable=False),
        sa.Column("context", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=False),
        sa.Column("last_command_id", sa.Uuid(), nullable=True),
        sa.Column("last_command_type", sa.String(length=100), nullable=True),
        sa.Column("last_command_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failure_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sagas")),
        sa.UniqueConstraint("payment_id", "saga_type", name="uq_sagas_payment_id_saga_type"),
        sa.CheckConstraint(_in("status", SAGA_STATUSES), name=op.f("ck_sagas_status_valid")),
        sa.CheckConstraint(_in("saga_type", SAGA_TYPES), name=op.f("ck_sagas_saga_type_valid")),
        sa.CheckConstraint(_in("payment_type", PAYMENT_TYPES), name=op.f("ck_sagas_payment_type_valid")),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_sagas_attempts_non_negative")),
    )
    op.create_index("ix_sagas_customer_id", "sagas", ["customer_id"])
    op.create_index("ix_sagas_created_at", "sagas", ["created_at"])
    op.create_index("ix_sagas_status_created_at", "sagas", ["status", "created_at"])
    # Recovery loop scan: only sagas waiting on a reply. / Kurtarma taraması: yalnızca yanıt bekleyen sagalar.
    op.create_index("ix_sagas_retry_due", "sagas", ["next_retry_at"],
                    postgresql_where=sa.text("status IN ('RUNNING', 'COMPENSATING')"))

    op.create_table(
        "saga_steps",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("saga_id", sa.Uuid(), nullable=False),
        sa.Column("step", sa.String(length=40), nullable=False),
        sa.Column("service", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("command_id", sa.Uuid(), nullable=True),
        sa.Column("reply_event_id", sa.Uuid(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saga_steps")),
        sa.ForeignKeyConstraint(["saga_id"], ["sagas.id"], name=op.f("fk_saga_steps_saga_id_sagas"),
                                ondelete="CASCADE"),
        sa.CheckConstraint(_in("status", STEP_STATUSES), name=op.f("ck_saga_steps_status_valid")),
    )
    op.create_index("ix_saga_steps_saga_id_id", "saga_steps", ["saga_id", "id"])

    # Shared messaging tables (ARCHITECTURE §9.1) / Ortak mesajlaşma tabloları
    op.create_table(
        "outbox_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("topic", sa.String(length=200), nullable=False),
        sa.Column("message_key", sa.String(length=200), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outbox_messages")),
        sa.UniqueConstraint("event_id", name=op.f("uq_outbox_messages_event_id")),
    )
    op.create_index("ix_outbox_messages_event_type", "outbox_messages", ["event_type"])
    op.create_index("ix_outbox_pending", "outbox_messages", ["available_at", "id"],
                    postgresql_where=sa.text("status = 'PENDING'"))

    op.create_table(
        "processed_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("consumer", sa.String(length=100), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=100), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_processed_events")),
    )
    op.create_index("uq_processed_consumer_event", "processed_events", ["consumer", "event_id"], unique=True)


def downgrade() -> None:
    op.drop_table("processed_events")
    op.drop_table("outbox_messages")
    op.drop_table("saga_steps")
    op.drop_table("sagas")
