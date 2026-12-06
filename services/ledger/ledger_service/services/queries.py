"""Read side of the ledger: explorer, balances, trial balance – with object-level authorization.

Defterin okuma tarafı: gezgin, bakiyeler, mizan – nesne düzeyi yetkilendirme ile.

Object-level rule (ARCHITECTURE §10.3): a customer only sees entries that touch one of their own ledger
accounts and, inside such an entry, only their own lines. Anything else is ``404`` (no existence leak).
Nesne düzeyi kural: müşteri yalnızca kendi hesaplarına dokunan kayıtları ve bu kayıtlarda yalnızca kendi
satırlarını görür. Diğer her şey ``404`` döner (varlık bilgisi sızdırılmaz).
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from finflow_common.auth.principal import Principal
from finflow_common.errors import NotFound
from finflow_common.fastapi_support import Page, PageParams
from finflow_common.money import SUPPORTED_CURRENCIES
from sqlalchemy.orm import Session

from ledger_service.api.schemas import (
    AccountBalanceOut,
    BalanceItem,
    BalancesOut,
    EntryOut,
    LedgerAccountOut,
    LineOut,
    TrialBalanceCurrency,
    TrialBalanceOut,
)
from ledger_service.models import JournalEntry
from ledger_service.repositories import AccountFilters, EntryFilters, LedgerRepository


def _entry_out(entry: JournalEntry, principal: Principal | None) -> EntryOut:
    lines = entry.lines
    if principal is not None and principal.is_customer:
        lines = [line for line in lines if line.ledger_account.customer_id == principal.user_id]
    return EntryOut(
        id=entry.id,
        reference=entry.reference,
        entry_type=entry.entry_type,
        payment_id=entry.payment_id,
        currency=entry.currency,
        description=entry.description,
        reverses_entry_id=entry.reverses_entry_id,
        reversed_by_entry_id=entry.reversed_by.id if entry.reversed_by is not None else None,
        correlation_id=entry.correlation_id,
        posted_at=entry.posted_at,
        lines=[
            LineOut(
                line_no=line.line_no,
                account_ref=line.ledger_account.account_ref,
                ledger_account_id=line.ledger_account_id,
                direction=line.direction,
                amount=line.amount,
                balance_after=line.balance_after,
                currency=line.currency,
            )
            for line in lines
        ],
    )


def list_entries(session: Session, principal: Principal, filters: EntryFilters, page: PageParams) -> Page[EntryOut]:
    if principal.is_customer:
        filters = replace(filters, customer_id=principal.user_id)
    rows, total = LedgerRepository(session).list_entries(filters, page.offset, page.page_size)
    return Page[EntryOut].build([_entry_out(e, principal) for e in rows], page.page, page.page_size, total)


def get_entry(session: Session, principal: Principal, entry_id: uuid.UUID) -> EntryOut:
    repo = LedgerRepository(session)
    entry = repo.get_entry(entry_id)
    if entry is None or (principal.is_customer and not repo.entry_touches_customer(entry_id, principal.user_id)):
        raise NotFound("Journal entry")
    return _entry_out(entry, principal)


def list_accounts(session: Session, filters: AccountFilters, page: PageParams) -> Page[LedgerAccountOut]:
    rows, total = LedgerRepository(session).list_accounts(filters, page.offset, page.page_size)
    return Page[LedgerAccountOut].build([LedgerAccountOut.model_validate(r) for r in rows], page.page,
                                        page.page_size, total)


def account_balance(session: Session, principal: Principal, account_ref: str) -> AccountBalanceOut:
    repo = LedgerRepository(session)
    account = repo.get_account(account_ref)
    if account is None or not principal.can_access_customer(account.customer_id):
        raise NotFound("Ledger account")
    debits, credits, entries = repo.account_totals(account.id)
    return AccountBalanceOut(account_ref=account.account_ref, currency=account.currency, balance=account.balance,
                             total_debits=debits, total_credits=credits, entry_count=entries)


def trial_balance(session: Session) -> TrialBalanceOut:
    """INV-2: globally Σdebits = Σcredits per currency. / Küresel olarak para birimi başına Σborç = Σalacak."""
    repo = LedgerRepository(session)
    totals = repo.totals_by_currency()
    currencies = []
    for currency in sorted(SUPPORTED_CURRENCIES | set(totals)):
        debits, credits = totals.get(currency, (Decimal("0"), Decimal("0")))
        currencies.append(TrialBalanceCurrency(currency=currency, total_debits=debits, total_credits=credits,
                                               difference=debits - credits, balanced=debits == credits))
    return TrialBalanceOut(
        currencies=currencies,
        all_balanced=all(c.balanced for c in currencies),
        entry_count=repo.entry_count(),
        generated_at=datetime.now(UTC),
    )


def balances_report(session: Session, offset: int = 0, limit: int | None = None) -> BalancesOut:
    rows = LedgerRepository(session).balances_with_recomputed()
    items = [
        BalanceItem(account_ref=r["account_ref"], customer_id=r["customer_id"], currency=r["currency"],
                    balance=r["balance"], computed_balance=r["computed_balance"],
                    matches=r["balance"] == r["computed_balance"])
        for r in rows
    ]
    mismatched = sum(1 for i in items if not i.matches)
    window = items[offset: offset + limit] if limit is not None else items[offset:]
    return BalancesOut(items=window, total=len(items), mismatched=mismatched)


def missing_references(session: Session, references: list[str]) -> list[str]:
    wanted = list(dict.fromkeys(references))
    found = LedgerRepository(session).existing_references(wanted)
    return [r for r in wanted if r not in found]
