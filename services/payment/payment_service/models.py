"""SQLAlchemy ORM models of the payment database (ARCHITECTURE §9 "payment db").

Ödeme veritabanının SQLAlchemy ORM modelleri (ARCHITECTURE §9).

Money columns are ``NUMERIC(20,4)`` mapped to ``Decimal`` – never ``float``.
Para sütunları ``NUMERIC(20,4)`` olup ``Decimal``'e eşlenir – asla ``float`` kullanılmaz.
Every constraint here is mirrored 1:1 by the hand-written Alembic migration.
Buradaki her kısıt, elle yazılmış Alembic göçünde birebir bulunur.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from finflow_common.events.schemas import PaymentStatus, PaymentType
from payment_service.db import Base

MONEY = Numeric(20, 4, asdecimal=True)


def _in_list(column: str, values: list[str]) -> str:
    quoted = ", ".join(f"'{v}'" for v in values)
    return f"{column} IN ({quoted})"


PAYMENT_STATUSES = [s.value for s in PaymentStatus]
PAYMENT_TYPES = [t.value for t in PaymentType]

#: Account shape per payment type (DB-level guard). / Ödeme tipine göre hesap kuralı (veritabanı koruması).
PAYMENT_ACCOUNTS_CHECK = (
    "(payment_type IN ('TRANSFER', 'WALLET_TRANSFER', 'REFUND') AND source_account_id IS NOT NULL "
    "AND destination_account_id IS NOT NULL AND source_account_id <> destination_account_id) "
    "OR (payment_type = 'DEPOSIT' AND source_account_id IS NULL AND destination_account_id IS NOT NULL) "
    "OR (payment_type = 'WITHDRAWAL' AND source_account_id IS NOT NULL AND destination_account_id IS NULL)"
)


class Payment(Base):
    """A payment and its current lifecycle status. / Bir ödeme ve mevcut yaşam döngüsü durumu."""

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(_in_list("payment_type", PAYMENT_TYPES), name="ck_payments_payment_type"),
        CheckConstraint(_in_list("status", PAYMENT_STATUSES), name="ck_payments_status"),
        CheckConstraint("amount > 0 AND amount <= 1000000000", name="ck_payments_amount_range"),
        # INV-13 at the database level: Σ refunds never exceed the original amount.
        # INV-13 veritabanı düzeyinde: iadelerin toplamı asıl tutarı asla aşamaz.
        CheckConstraint("refunded_amount >= 0 AND refunded_amount <= amount", name="ck_payments_refunded_amount"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_payments_currency"),
        CheckConstraint(PAYMENT_ACCOUNTS_CHECK, name="ck_payments_accounts"),
        CheckConstraint("(payment_type = 'REFUND') = (original_payment_id IS NOT NULL)",
                        name="ck_payments_refund_original"),
        Index("ix_payments_scheduled_due", "scheduled_for",
              postgresql_where=text("status = 'CREATED' AND dispatched_at IS NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    payment_type: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    initiator_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    source_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    destination_account_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    description: Mapped[str | None] = mapped_column(String(255))
    scheduled_for: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    #: When ``payment.requested`` was written (NULL = scheduled and not yet due).
    #: ``payment.requested`` olayının yazıldığı an (NULL = zamanlanmış, henüz vadesi gelmemiş).
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    original_payment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payments.id", name="fk_payments_original_payment"), index=True
    )
    refunded_amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False, default=Decimal("0"),
                                                     server_default=text("0"))
    cancellation_requested: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                                         server_default=text("false"))
    ledger_reference: Mapped[str | None] = mapped_column(String(100))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    #: Correlation id of the creating request, reused when a scheduled payment is dispatched.
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now(), index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                 server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))

    __mapper_args__ = {"version_id_col": version}


class PaymentStatusHistory(Base):
    """Append-only status history (DB trigger forbids UPDATE/DELETE).

    Yalnızca eklenebilir durum geçmişi (veritabanı tetikleyicisi UPDATE/DELETE'i engeller).
    """

    __tablename__ = "payment_status_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("payments.id", name="fk_payment_status_history_payment"), nullable=False, index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str] = mapped_column(String(20), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str | None] = mapped_column(Text)
    actor: Mapped[str] = mapped_column(String(120), nullable=False)
    saga_step: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class IdempotencyKey(Base):
    """Stored idempotent request: scope, fingerprint and the response to replay (INV-8).

    Saklanan idempotent istek: kapsam, parmak izi ve tekrar döndürülecek yanıt (INV-8).
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        UniqueConstraint("client_id", "operation", "key", name="uq_idempotency_client_operation_key"),
        CheckConstraint("char_length(request_fingerprint) = 64", name="ck_idempotency_fingerprint"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    client_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    operation: Mapped[str] = mapped_column(String(100), nullable=False)
    key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resource_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)


class AccountDirectoryEntry(Base):
    """Local projection of accounts (from ``account.created`` / ``account.status_changed``).

    Hesapların yerel projeksiyonu (``account.created`` / ``account.status_changed`` olaylarından).
    ``status_changed_at`` is the source timestamp of ``status``; older events never overwrite newer state.
    """

    __tablename__ = "account_directory"
    __table_args__ = (
        UniqueConstraint("account_number", name="uq_account_directory_account_number"),
        CheckConstraint("status IN ('ACTIVE', 'FROZEN', 'CLOSED')", name="ck_account_directory_status"),
        CheckConstraint("account_type IN ('CHECKING', 'SAVINGS', 'WALLET')", name="ck_account_directory_type"),
        CheckConstraint("source IN ('EVENT', 'API')", name="ck_account_directory_source"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    customer_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    account_number: Mapped[str] = mapped_column(String(34), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    account_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(8), nullable=False, server_default=text("'EVENT'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
