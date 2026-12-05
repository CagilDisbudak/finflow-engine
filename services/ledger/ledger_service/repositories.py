"""Data access for ledger accounts and journal entries (repository pattern).

Defter hesapları ve yevmiye kayıtları için veri erişimi (repository deseni).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, Select, case, exists, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from ledger_service.models import JournalEntry, JournalLine, LedgerAccount

ZERO = Decimal("0")


@dataclass(frozen=True)
class EntryFilters:
    account_ref: str | None = None
    payment_id: uuid.UUID | None = None
    reference: str | None = None
    entry_type: str | None = None
    currency: str | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    #: Restrict to entries touching this customer's ledger accounts (object-level authorization).
    #: Yalnızca bu müşterinin hesaplarına dokunan kayıtlar (nesne düzeyi yetkilendirme).
    customer_id: uuid.UUID | None = None
    descending: bool = True


@dataclass(frozen=True)
class AccountFilters:
    currency: str | None = None
    account_class: str | None = None
    customer_id: uuid.UUID | None = None
    search: str | None = None


def _entry_load_options() -> list[Any]:
    # lines (+ joined ledger account) and the reversal link in a constant number of queries – no N+1.
    # Satırlar, hesaplar ve ters kayıt bağlantısı sabit sayıda sorguyla yüklenir – N+1 yok.
    return [
        selectinload(JournalEntry.lines).joinedload(JournalLine.ledger_account),
        selectinload(JournalEntry.reversed_by).load_only(JournalEntry.id, JournalEntry.reference),
        selectinload(JournalEntry.reverses).load_only(JournalEntry.id, JournalEntry.reference),
    ]


class LedgerRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------------------- accounts
    def lock_accounts(self, account_refs: Iterable[str]) -> dict[str, LedgerAccount]:
        """``SELECT … FOR UPDATE`` the accounts **ordered by id** so concurrent postings never deadlock.

        Hesapları **id sırasıyla** kilitler; böylece eşzamanlı kayıtlar asla kilitlenmeye (deadlock) girmez.
        """
        refs = sorted(set(account_refs))
        if not refs:
            return {}
        rows = self.session.execute(
            select(LedgerAccount)
            .where(LedgerAccount.account_ref.in_(refs))
            .order_by(LedgerAccount.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalars().all()
        return {row.account_ref: row for row in rows}

    def get_account(self, account_ref: str) -> LedgerAccount | None:
        return self.session.execute(
            select(LedgerAccount).where(LedgerAccount.account_ref == account_ref)
        ).scalar_one_or_none()

    def create_account_if_absent(self, **values: Any) -> bool:
        """Idempotent insert keyed by ``account_ref``; ``True`` if a row was created. / Idempotent ekleme."""
        stmt = (
            insert(LedgerAccount)
            .values(id=values.pop("id", None) or uuid.uuid4(), **values)
            .on_conflict_do_nothing(index_elements=["account_ref"])
            .returning(LedgerAccount.id)
        )
        return self.session.execute(stmt).first() is not None

    def list_accounts(self, filters: AccountFilters, offset: int, limit: int) -> tuple[Sequence[LedgerAccount], int]:
        conditions: list[ColumnElement[bool]] = []
        if filters.currency:
            conditions.append(LedgerAccount.currency == filters.currency)
        if filters.account_class:
            conditions.append(LedgerAccount.account_class == filters.account_class)
        if filters.customer_id:
            conditions.append(LedgerAccount.customer_id == filters.customer_id)
        if filters.search:
            pattern = "%" + filters.search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            conditions.append(LedgerAccount.account_ref.ilike(pattern, escape="\\"))
        total = self.session.execute(select(func.count()).select_from(LedgerAccount).where(*conditions)).scalar_one()
        rows = self.session.execute(
            select(LedgerAccount).where(*conditions).order_by(LedgerAccount.account_ref).offset(offset).limit(limit)
        ).scalars().all()
        return rows, int(total)

    def account_totals(self, ledger_account_id: uuid.UUID) -> tuple[Decimal, Decimal, int]:
        """``(Σdebits, Σcredits, distinct entries)`` of one account. / Tek hesabın toplamları."""
        row = self.session.execute(
            select(
                func.coalesce(func.sum(case((JournalLine.direction == "DEBIT", JournalLine.amount), else_=ZERO)), ZERO),
                func.coalesce(func.sum(case((JournalLine.direction == "CREDIT", JournalLine.amount), else_=ZERO)),
                              ZERO),
                func.count(func.distinct(JournalLine.entry_id)),
            ).where(JournalLine.ledger_account_id == ledger_account_id)
        ).one()
        return Decimal(row[0]), Decimal(row[1]), int(row[2])

    def balances_with_recomputed(self) -> list[dict[str, Any]]:
        """Stored balance vs. balance recomputed from journal lines, per account.

        Hesap başına saklanan bakiye ile yevmiye satırlarından yeniden hesaplanan bakiye.
        """
        signed = case((JournalLine.direction == LedgerAccount.normal_side, JournalLine.amount),
                      else_=-JournalLine.amount)
        rows = self.session.execute(
            select(
                LedgerAccount.account_ref,
                LedgerAccount.customer_id,
                LedgerAccount.currency,
                LedgerAccount.balance,
                LedgerAccount.allow_negative,
                func.coalesce(func.sum(signed), ZERO).label("computed"),
            )
            .outerjoin(JournalLine, JournalLine.ledger_account_id == LedgerAccount.id)
            .group_by(LedgerAccount.id)
            .order_by(LedgerAccount.account_ref)
        ).all()
        return [
            {
                "account_ref": r.account_ref,
                "customer_id": r.customer_id,
                "currency": r.currency,
                "balance": Decimal(r.balance),
                "computed_balance": Decimal(r.computed),
                "allow_negative": r.allow_negative,
            }
            for r in rows
        ]

    # -------------------------------------------------------------------------------- entries
    def get_entry_by_reference(self, reference: str) -> JournalEntry | None:
        return self.session.execute(
            select(JournalEntry).where(JournalEntry.reference == reference).options(*_entry_load_options())
        ).scalar_one_or_none()

    def get_entry(self, entry_id: uuid.UUID) -> JournalEntry | None:
        return self.session.execute(
            select(JournalEntry).where(JournalEntry.id == entry_id).options(*_entry_load_options())
        ).scalar_one_or_none()

    def get_reversal_of(self, entry_id: uuid.UUID) -> JournalEntry | None:
        return self.session.execute(
            select(JournalEntry).where(JournalEntry.reverses_entry_id == entry_id).options(*_entry_load_options())
        ).scalar_one_or_none()

    def entry_touches_customer(self, entry_id: uuid.UUID, customer_id: uuid.UUID) -> bool:
        return bool(self.session.execute(select(_touches_customer(customer_id, entry_id))).scalar())

    def _entry_conditions(self, f: EntryFilters) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if f.payment_id:
            conditions.append(JournalEntry.payment_id == f.payment_id)
        if f.reference:
            conditions.append(JournalEntry.reference == f.reference)
        if f.entry_type:
            conditions.append(JournalEntry.entry_type == f.entry_type)
        if f.currency:
            conditions.append(JournalEntry.currency == f.currency)
        if f.date_from:
            conditions.append(JournalEntry.posted_at >= f.date_from)
        if f.date_to:
            conditions.append(JournalEntry.posted_at <= f.date_to)
        if f.account_ref:
            conditions.append(
                exists(
                    select(JournalLine.id)
                    .join(LedgerAccount, LedgerAccount.id == JournalLine.ledger_account_id)
                    .where(JournalLine.entry_id == JournalEntry.id, LedgerAccount.account_ref == f.account_ref)
                )
            )
        if f.customer_id:
            conditions.append(_touches_customer(f.customer_id))
        return conditions

    def list_entries(self, f: EntryFilters, offset: int, limit: int) -> tuple[Sequence[JournalEntry], int]:
        conditions = self._entry_conditions(f)
        total = self.session.execute(select(func.count()).select_from(JournalEntry).where(*conditions)).scalar_one()
        order = (JournalEntry.posted_at.desc(), JournalEntry.id.desc()) if f.descending else (
            JournalEntry.posted_at.asc(), JournalEntry.id.asc())
        stmt: Select[tuple[JournalEntry]] = (
            select(JournalEntry).where(*conditions).order_by(*order).offset(offset).limit(limit)
            .options(*_entry_load_options())
        )
        return self.session.execute(stmt).scalars().all(), int(total)

    def existing_references(self, references: Sequence[str]) -> set[str]:
        if not references:
            return set()
        return set(
            self.session.execute(select(JournalEntry.reference).where(JournalEntry.reference.in_(references)))
            .scalars()
            .all()
        )

    # ---------------------------------------------------------------------------- trial balance
    def totals_by_currency(self) -> dict[str, tuple[Decimal, Decimal]]:
        rows = self.session.execute(
            select(
                JournalLine.currency,
                func.coalesce(func.sum(case((JournalLine.direction == "DEBIT", JournalLine.amount), else_=ZERO)), ZERO),
                func.coalesce(func.sum(case((JournalLine.direction == "CREDIT", JournalLine.amount), else_=ZERO)),
                              ZERO),
            ).group_by(JournalLine.currency)
        ).all()
        return {r[0]: (Decimal(r[1]), Decimal(r[2])) for r in rows}

    def entry_count(self) -> int:
        return int(self.session.execute(select(func.count()).select_from(JournalEntry)).scalar_one())


def _touches_customer(customer_id: uuid.UUID, entry_id: uuid.UUID | None = None) -> ColumnElement[bool]:
    entry_ref: Any = entry_id if entry_id is not None else JournalEntry.id
    return exists(
        select(JournalLine.id)
        .join(LedgerAccount, LedgerAccount.id == JournalLine.ledger_account_id)
        .where(JournalLine.entry_id == entry_ref, LedgerAccount.customer_id == customer_id)
    )
