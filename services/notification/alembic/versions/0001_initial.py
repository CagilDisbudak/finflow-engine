"""Initial notification schema: notifications + shared outbox/inbox tables.

İlk bildirim şeması: bildirimler + ortak outbox/inbox tabloları.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("event_id", sa.Uuid, nullable=False),
        sa.Column("channel", sa.String(16), nullable=False),
        sa.Column("customer_id", sa.Uuid, nullable=False),
        sa.Column("template", sa.String(40), nullable=False),
        sa.Column("payment_id", sa.Uuid),
        sa.Column("subject", sa.Text, nullable=False),
        sa.Column("body", sa.Text, nullable=False),
        sa.Column("subject_tr", sa.Text, nullable=False),
        sa.Column("body_tr", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("recipient", sa.String(320)),
        sa.Column("params", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("read_at", TS),
        sa.Column("sent_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("event_id", "channel", name="uq_notifications_event_channel"),
        sa.CheckConstraint("channel IN ('IN_APP','EMAIL')", name="ck_notifications_channel"),
    )
    op.create_index("ix_notifications_customer_id", "notifications", ["customer_id"])
    op.create_index("ix_notifications_customer_created", "notifications", ["customer_id", "created_at"])
    # Fast unread-count lookups / Okunmamış sayısı için kısmi indeks
    op.create_index("ix_notifications_unread", "notifications", ["customer_id"],
                    postgresql_where=sa.text("read_at IS NULL AND channel = 'IN_APP'"))

    # ------------------------------------------------------------------ shared outbox / inbox (ARCHITECTURE §9.1)
    op.create_table(
        "outbox_messages",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("event_id", sa.Uuid, nullable=False, unique=True),
        sa.Column("topic", sa.String(200), nullable=False),
        sa.Column("message_key", sa.String(200), nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("headers", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("status", sa.String(16), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text),
        sa.Column("available_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", TS),
    )
    op.create_index("ix_outbox_messages_event_type", "outbox_messages", ["event_type"])
    op.create_index("ix_outbox_pending", "outbox_messages", ["available_at", "id"],
                    postgresql_where=sa.text("status = 'PENDING'"))
    op.create_table(
        "processed_events",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("consumer", sa.String(100), nullable=False),
        sa.Column("event_id", sa.Uuid, nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("processed_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("uq_processed_consumer_event", "processed_events", ["consumer", "event_id"], unique=True)


def downgrade() -> None:
    op.drop_table("processed_events")
    op.drop_table("outbox_messages")
    op.drop_table("notifications")
