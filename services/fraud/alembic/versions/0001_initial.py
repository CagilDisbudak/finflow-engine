"""Initial fraud schema: projections, settings, assessments, alerts, model registry, outbox/inbox.

İlk dolandırıcılık şeması: projeksiyonlar, ayarlar, değerlendirmeler, uyarılar, model kaydı, outbox/inbox.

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
MONEY = sa.Numeric(20, 4)


def upgrade() -> None:
    # ------------------------------------------------------------------ behavioural projections
    op.create_table(
        "customer_profiles",
        sa.Column("customer_id", sa.Uuid, primary_key=True),
        sa.Column("role", sa.String(20), nullable=False, server_default="CUSTOMER"),
        sa.Column("registered_at", TS, nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "account_profiles",
        sa.Column("account_id", sa.Uuid, primary_key=True),
        sa.Column("customer_id", sa.Uuid, nullable=False),
        sa.Column("account_type", sa.String(20), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("opened_at", TS, nullable=False),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_account_profiles_customer_id", "account_profiles", ["customer_id"])
    op.create_table(
        "payment_observations",
        sa.Column("payment_id", sa.Uuid, primary_key=True),
        sa.Column("payment_type", sa.String(20), nullable=False),
        sa.Column("customer_id", sa.Uuid, nullable=False),
        sa.Column("initiator_id", sa.Uuid, nullable=False),
        sa.Column("source_account_id", sa.Uuid),
        sa.Column("destination_account_id", sa.Uuid),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("requested_at", TS, nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="CREATED"),
        sa.Column("final_status", sa.String(20)),
        sa.Column("completed_at", TS),
        sa.Column("failed_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("amount > 0", name="ck_payment_observations_amount_positive"),
    )
    op.create_index("ix_payment_observations_customer_time", "payment_observations", ["customer_id", "requested_at"])
    op.create_index("ix_payment_observations_source_time", "payment_observations",
                    ["source_account_id", "requested_at"])
    op.create_table(
        "known_beneficiaries",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("source_account_id", sa.Uuid, nullable=False),
        sa.Column("destination_account_id", sa.Uuid, nullable=False),
        sa.Column("first_completed_at", TS, nullable=False),
        sa.Column("last_completed_at", TS, nullable=False),
        sa.Column("completed_count", sa.Integer, nullable=False, server_default="1"),
        sa.UniqueConstraint("source_account_id", "destination_account_id", name="uq_known_beneficiary"),
    )

    # ------------------------------------------------------------------ settings (single row)
    op.create_table(
        "fraud_settings",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("medium_threshold", sa.Integer, nullable=False),
        sa.Column("high_threshold", sa.Integer, nullable=False),
        sa.Column("critical_threshold", sa.Integer, nullable=False),
        sa.Column("large_amount", MONEY, nullable=False),
        sa.Column("large_amount_ratio", sa.Float, nullable=False),
        sa.Column("velocity_window_minutes", sa.Integer, nullable=False),
        sa.Column("velocity_max_count", sa.Integer, nullable=False),
        sa.Column("new_account_days", sa.Integer, nullable=False),
        sa.Column("zscore_threshold", sa.Float, nullable=False),
        sa.Column("min_history", sa.Integer, nullable=False),
        sa.Column("failed_attempts_threshold", sa.Integer, nullable=False),
        sa.Column("unusual_daily_multiplier", sa.Float, nullable=False),
        sa.Column("unusual_hour_min_history", sa.Integer, nullable=False),
        sa.Column("llm_enabled", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by", sa.Uuid),
        sa.CheckConstraint("id = 1", name="ck_fraud_settings_single_row"),
        sa.CheckConstraint(
            "0 < medium_threshold AND medium_threshold < high_threshold AND high_threshold < critical_threshold "
            "AND critical_threshold <= 100",
            name="ck_fraud_settings_threshold_order",
        ),
        sa.CheckConstraint("large_amount > 0", name="ck_fraud_settings_large_amount_positive"),
    )
    op.execute(
        "INSERT INTO fraud_settings (id, medium_threshold, high_threshold, critical_threshold, large_amount, "
        "large_amount_ratio, velocity_window_minutes, velocity_max_count, new_account_days, zscore_threshold, "
        "min_history, failed_attempts_threshold, unusual_daily_multiplier, unusual_hour_min_history, llm_enabled) "
        "VALUES (1, 30, 70, 85, 5000.00, 5.0, 10, 5, 7, 3.0, 5, 3, 3.0, 10, false)"
    )

    # ------------------------------------------------------------------ assessments & alerts
    op.create_table(
        "fraud_assessments",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("payment_id", sa.Uuid, nullable=False, unique=True),
        sa.Column("saga_id", sa.Uuid, nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("source_event_id", sa.Uuid, nullable=False),
        sa.Column("customer_id", sa.Uuid),
        sa.Column("payment_type", sa.String(20), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("score", sa.Integer, nullable=False),
        sa.Column("risk_level", sa.String(10), nullable=False),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("rule_hits", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("features", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("anomaly_score", sa.Float),
        sa.Column("anomaly_points", sa.Integer, nullable=False, server_default="0"),
        sa.Column("model_version", sa.String(40), nullable=False),
        sa.Column("explanation", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("llm_explanation", JSONB),
        sa.Column("forced_by_simulation", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("score BETWEEN 0 AND 100", name="ck_fraud_assessments_score_range"),
        sa.CheckConstraint("risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="ck_fraud_assessments_level"),
        sa.CheckConstraint("decision IN ('APPROVE','REVIEW','REJECT')", name="ck_fraud_assessments_decision"),
    )
    op.create_index("ix_fraud_assessments_customer_id", "fraud_assessments", ["customer_id"])
    op.create_index("ix_fraud_assessments_risk_level", "fraud_assessments", ["risk_level"])
    op.create_index("ix_fraud_assessments_created_at", "fraud_assessments", ["created_at"])

    # Decisions are immutable: only the optional LLM explanation may be updated; rows are never deleted.
    # Kararlar değiştirilemez: yalnızca isteğe bağlı LLM açıklaması güncellenebilir; satırlar silinemez.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION fraud_assessment_immutable() RETURNS trigger AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            RAISE EXCEPTION 'fraud_assessments are append-only: delete is forbidden';
          END IF;
          IF NEW.payment_id IS DISTINCT FROM OLD.payment_id
             OR NEW.score IS DISTINCT FROM OLD.score
             OR NEW.risk_level IS DISTINCT FROM OLD.risk_level
             OR NEW.decision IS DISTINCT FROM OLD.decision
             OR NEW.rule_hits IS DISTINCT FROM OLD.rule_hits
             OR NEW.anomaly_score IS DISTINCT FROM OLD.anomaly_score
             OR NEW.model_version IS DISTINCT FROM OLD.model_version
             OR NEW.amount IS DISTINCT FROM OLD.amount THEN
            RAISE EXCEPTION 'fraud assessment decisions are immutable';
          END IF;
          RETURN NEW;
        END
        $$ LANGUAGE plpgsql;
        """
    )
    op.execute(
        "CREATE TRIGGER trg_fraud_assessment_immutable BEFORE UPDATE OR DELETE ON fraud_assessments "
        "FOR EACH ROW EXECUTE FUNCTION fraud_assessment_immutable()"
    )

    op.create_table(
        "fraud_alerts",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("assessment_id", sa.Uuid, sa.ForeignKey("fraud_assessments.id", ondelete="RESTRICT"),
                  nullable=False, unique=True),
        sa.Column("payment_id", sa.Uuid, nullable=False, unique=True),
        sa.Column("saga_id", sa.Uuid, nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("customer_id", sa.Uuid),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("risk_level", sa.String(10), nullable=False),
        sa.Column("risk_score", sa.Integer, nullable=False),
        sa.Column("decision", sa.String(10), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("anomaly_score", sa.Float),
        sa.Column("model_version", sa.String(40), nullable=False),
        sa.Column("rule_hits", JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("explanation", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("llm_explanation", JSONB),
        sa.Column("reviewer_id", sa.Uuid),
        sa.Column("review_notes", sa.Text),
        sa.Column("reviewed_at", TS),
        sa.Column("created_at", TS, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('OPEN','APPROVED','REJECTED','AUTO_APPROVED','AUTO_REJECTED')",
                           name="ck_fraud_alerts_status"),
        sa.CheckConstraint("risk_level IN ('LOW','MEDIUM','HIGH','CRITICAL')", name="ck_fraud_alerts_level"),
    )
    op.create_index("ix_fraud_alerts_status", "fraud_alerts", ["status"])
    op.create_index("ix_fraud_alerts_created_at", "fraud_alerts", ["created_at"])

    op.create_table(
        "model_versions",
        sa.Column("version", sa.String(40), primary_key=True),
        sa.Column("trained_at", TS),
        sa.Column("metadata", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("registered_at", TS, nullable=False, server_default=sa.func.now()),
    )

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
    op.drop_table("model_versions")
    op.drop_table("fraud_alerts")
    op.execute("DROP TRIGGER IF EXISTS trg_fraud_assessment_immutable ON fraud_assessments")
    op.execute("DROP FUNCTION IF EXISTS fraud_assessment_immutable()")
    op.drop_table("fraud_assessments")
    op.drop_table("fraud_settings")
    op.drop_table("known_beneficiaries")
    op.drop_table("payment_observations")
    op.drop_table("account_profiles")
    op.drop_table("customer_profiles")
