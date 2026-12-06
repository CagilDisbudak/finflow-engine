"""SQLAlchemy ORM models of the ledger database (ARCHITECTURE §9).

Defter veritabanının SQLAlchemy ORM modelleri (ARCHITECTURE §9).

The schema itself (CHECK constraints, append-only and balance triggers, seed accounts) is created by the
hand-written Alembic migration ``0001``; these models mirror it exactly.
Şema (CHECK kısıtları, değiştirilemezlik ve denge tetikleyicileri, sistem hesapları) elle yazılmış ``0001``
migration'ı ile oluşturulur; bu modeller onu birebir yansıtır.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ledger_service.db import Base

#: NUMERIC(20,4) – never float. / Asla float değil.
Money = Numeric(20, 4, asdecimal=True)


class LedgerAccount(Base):
    """A ledger (GL) account: customer liability or system cash asset. / Defter hesabı."""

    __tablename__ = "ledger_accounts"
    __table_args__ = (
        CheckConstraint("account_class IN ('LIABILITY', 'ASSET', 'INCOME')", name="account_class"),
        CheckConstraint("normal_side IN ('DEBIT', 'CREDIT')", name="normal_side"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        # INV-12 backstop: a non-negative account can never be stored below zero.
        # INV-12 güvencesi: negatif olamayan hesap asla sıfırın altında saklanamaz.
        CheckConstraint("allow_negative OR balance >= 0", name="non_negative_balance"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    account_ref: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    customer_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    account_class: Mapped[str] = mapped_column(String(16), nullable=False)
    normal_side: Mapped[str] = mapped_column(String(6), nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    allow_negative: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                                 server_default=text("false"))
    balance: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0"), server_default=text("0"))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(),
                                                 onupdate=func.now())


class JournalEntry(Base):
    """An immutable, balanced journal entry (INV-1, INV-3, INV-4, INV-5). / Değiştirilemez, dengeli kayıt."""

    __tablename__ = "journal_entries"
    __table_args__ = (
        CheckConstraint("entry_type IN ('TRANSFER', 'DEPOSIT', 'WITHDRAWAL', 'REFUND', 'REVERSAL', 'FX_REVALUATION')",
                        name="entry_type"),
        CheckConstraint("(entry_type = 'REVERSAL') = (reverses_entry_id IS NOT NULL)", name="reversal_link"),
        CheckConstraint("reverses_entry_id IS NULL OR reverses_entry_id <> id", name="not_self_reversal"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        Index("ix_journal_entries_entry_type_posted_at", "entry_type", "posted_at"),
        Index("ix_journal_entries_currency_posted_at", "currency", "posted_at"),
    )
    # fetch posted_at via RETURNING / posted_at RETURNING ile alınır
    __mapper_args__: ClassVar[dict[str, Any]] = {"eager_defaults": True}

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    entry_type: Mapped[str] = mapped_column(String(16), nullable=False)
    payment_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    description: Mapped[str | None] = mapped_column(String(500))
    reverses_entry_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("journal_entries.id"), unique=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(),
                                                index=True)

    lines: Mapped[list[JournalLine]] = relationship(
        back_populates="entry", order_by="JournalLine.line_no", cascade="save-update, merge"
    )
    #: The entry this one reverses (many-to-one). / Bu kaydın ters çevirdiği kayıt.
    reverses: Mapped[JournalEntry | None] = relationship(
        remote_side="JournalEntry.id", foreign_keys="JournalEntry.reverses_entry_id", viewonly=True
    )
    #: The reversal of this entry, if any (INV-5 guarantees at most one). / Bu kaydın ters kaydı.
    reversed_by: Mapped[JournalEntry | None] = relationship(
        foreign_keys="JournalEntry.reverses_entry_id", viewonly=True, uselist=False
    )


class JournalLine(Base):
    """One immutable debit or credit line. / Değiştirilemez tek borç veya alacak satırı."""

    __tablename__ = "journal_lines"
    __table_args__ = (
        CheckConstraint("direction IN ('DEBIT', 'CREDIT')", name="direction"),
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("line_no >= 1", name="line_no_positive"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency_format"),
        UniqueConstraint("entry_id", "line_no", name="uq_journal_lines_entry_id_line_no"),
        Index("ix_journal_lines_ledger_account_id_entry_id", "ledger_account_id", "entry_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    entry_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("journal_entries.id"), nullable=False, index=True)
    ledger_account_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("ledger_accounts.id"), nullable=False)
    direction: Mapped[str] = mapped_column(String(6), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(CHAR(3), nullable=False)
    line_no: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Running balance of the account right after this line (immutable audit trail).
    #: Bu satırdan hemen sonraki hesap bakiyesi (değiştirilemez denetim izi).
    balance_after: Mapped[Decimal] = mapped_column(Money, nullable=False)

    entry: Mapped[JournalEntry] = relationship(back_populates="lines")
    ledger_account: Mapped[LedgerAccount] = relationship(lazy="joined")


class FxRevaluationRun(Base):
    """One FX revaluation: positions valued at the run's rates and the booked delta (append-only audit).

    Tek bir kur değerlemesi: pozisyonların o anki kurlarla değeri ve deftere işlenen fark (denetim kaydı).
    """

    __tablename__ = "fx_revaluation_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    reference: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    rates: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    positions: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    net_position_base: Mapped[Decimal] = mapped_column(Money, nullable=False)
    previously_booked: Mapped[Decimal] = mapped_column(Money, nullable=False)
    delta: Mapped[Decimal] = mapped_column(Money, nullable=False)
    entry_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, nullable=True)  # FX_REVALUATION entry (no FK)
    triggered_by: Mapped[str] = mapped_column(String(64), nullable=False)


class LedgerAccountShard(Base):
    """Directory (kept in shard 0): which shard holds a customer's ledger account (ADR-0015).

    Dizin (parça 0'da): müşterinin defter hesabı hangi parçada."""

    __tablename__ = "ledger_account_shards"

    account_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    shard: Mapped[int] = mapped_column(Integer, nullable=False)
    tenant: Mapped[str] = mapped_column(String(32), nullable=False)

