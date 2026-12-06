"""Ledger shards: the account → shard directory (ADR-0015).

Defter parçaları: hesap → parça dizini.

Revision ID: 0003
Revises: 0002
"""

from __future__ import annotations

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE ledger_account_shards (
            account_ref varchar(64) NOT NULL,
            shard integer NOT NULL,
            tenant varchar(32) NOT NULL,
            CONSTRAINT pk_ledger_account_shards PRIMARY KEY (account_ref),
            CONSTRAINT ck_ledger_account_shards_shard CHECK (shard >= 0)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE ledger_account_shards")
