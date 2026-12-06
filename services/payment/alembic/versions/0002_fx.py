"""Cross-currency transfers: FX rate book, single-use quotes, FX columns on payments.

Dövizli transferler: kur defteri, tek kullanımlık teklifler, ödemelerde FX sütunları.

Revision ID: 0002_fx
Revises: 0001_initial
Create Date: 2026-12-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_fx"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TZ = sa.DateTime(timezone=True)
MONEY = sa.Numeric(20, 4)
RATE = sa.Numeric(20, 8)
FX_FIELDS_CHECK = (
    "(destination_amount IS NULL AND destination_currency IS NULL AND fx_rate IS NULL AND fx_mid_rate IS NULL "
    "AND fx_quote_id IS NULL) OR (destination_amount > 0 AND destination_currency IS NOT NULL "
    "AND destination_currency <> currency AND fx_rate > 0 AND fx_mid_rate > 0 AND fx_quote_id IS NOT NULL)"
)


def upgrade() -> None:
    op.create_table(
        "fx_rates",
        sa.Column("currency", sa.String(3), primary_key=True),
        sa.Column("mid_per_usd", RATE, nullable=False),
        sa.Column("updated_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_by", sa.String(64), nullable=False, server_default=sa.text("'seed'")),
        sa.CheckConstraint("mid_per_usd > 0", name="ck_fx_rates_positive"),
        sa.CheckConstraint("currency <> 'USD' OR mid_per_usd = 1", name="ck_fx_rates_base"),
    )
    op.execute("INSERT INTO fx_rates (currency, mid_per_usd) VALUES "
               "('USD', 1), ('EUR', 0.92), ('GBP', 0.79), ('TRY', 34.5)")
    op.create_table(
        "fx_quotes",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("customer_id", sa.Uuid, nullable=False, index=True),
        sa.Column("source_currency", sa.String(3), nullable=False),
        sa.Column("destination_currency", sa.String(3), nullable=False),
        sa.Column("source_amount", MONEY, nullable=False),
        sa.Column("mid_rate", RATE, nullable=False),
        sa.Column("rate", RATE, nullable=False),
        sa.Column("destination_amount", MONEY, nullable=False),
        sa.Column("mid_destination_amount", MONEY, nullable=False),
        sa.Column("spread_bps", sa.Integer, nullable=False),
        sa.Column("expires_at", TZ, nullable=False),
        sa.Column("used_at", TZ, nullable=True),
        sa.Column("created_at", TZ, nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("source_currency <> destination_currency", name="ck_fx_quotes_currencies"),
        sa.CheckConstraint("source_amount > 0 AND destination_amount > 0 AND rate > 0 AND mid_rate > 0",
                           name="ck_fx_quotes_positive"),
    )
    op.add_column("payments", sa.Column("destination_amount", MONEY, nullable=True))
    op.add_column("payments", sa.Column("destination_currency", sa.String(3), nullable=True))
    op.add_column("payments", sa.Column("fx_rate", RATE, nullable=True))
    op.add_column("payments", sa.Column("fx_mid_rate", RATE, nullable=True))
    op.add_column("payments", sa.Column("fx_quote_id", sa.Uuid, nullable=True))
    op.create_foreign_key("fk_payments_fx_quote", "payments", "fx_quotes", ["fx_quote_id"], ["id"])
    op.create_unique_constraint("payments_fx_quote_id_key", "payments", ["fx_quote_id"])
    op.create_check_constraint("ck_payments_fx_fields", "payments", FX_FIELDS_CHECK)


def downgrade() -> None:
    op.drop_constraint("ck_payments_fx_fields", "payments", type_="check")
    op.drop_constraint("payments_fx_quote_id_key", "payments", type_="unique")
    op.drop_constraint("fk_payments_fx_quote", "payments", type_="foreignkey")
    for column in ("fx_quote_id", "fx_mid_rate", "fx_rate", "destination_currency", "destination_amount"):
        op.drop_column("payments", column)
    op.drop_table("fx_quotes")
    op.drop_table("fx_rates")
