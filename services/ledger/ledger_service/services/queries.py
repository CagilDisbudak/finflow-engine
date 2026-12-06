"""Read side of the ledger: explorer, balances, trial balance – with object-level authorization.

Defterin okuma tarafı: gezgin, bakiyeler, mizan – nesne düzeyi yetkilendirme ile.

Object-level rule (ARCHITECTURE §10.3): a customer only sees entries that touch one of their own ledger
accounts and, inside such an entry, only their own lines. Anything else is ``404`` (no existence leak).
Nesne düzeyi kural: müşteri yalnızca kendi hesaplarına dokunan kayıtları ve bu kayıtlarda yalnızca kendi
satırlarını görür. Diğer her şey ``404`` döner (varlık bilgisi sızdırılmaz).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from finflow_common.auth.principal import Principal
from finflow_common.errors import NotFound
from finflow_common.fastapi_support import Page, PageParams
from finflow_common.money import SUPPORTED_CURRENCIES
from sqlalchemy import select
from sqlalchemy.orm import Session

from ledger_service.api.schemas import (
    AccountBalanceOut,
    BalanceItem,
    BalancesOut,
    EntryOut,
    IntershardClearing,
    LedgerAccountOut,
    LineOut,
    ShardTrialBalance,
    TrialBalanceCurrency,
    TrialBalanceOut,
)
from ledger_service.models import JournalEntry, LedgerAccount
from ledger_service.repositories import AccountFilters, EntryFilters, LedgerRepository

#: One session, or one per ledger shard (ADR-0015). / Tek oturum veya defter parçası başına bir oturum.
Sessions = Session | Mapping[int, Session]


def _shards(sessions: Sessions) -> dict[int, Session]:
    return dict(sorted(sessions.items())) if isinstance(sessions, Mapping) else {0: sessions}


def _entry_out(entry: JournalEntry, principal: Principal | None, shard: int = 0) -> EntryOut:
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
        shard=shard,
    )


def list_entries(sessions: Sessions, principal: Principal, filters: EntryFilters, page: PageParams) -> Page[EntryOut]:
    """Entries of every shard, merged in posting order. / Tüm parçaların kayıtları, kayıt sırasıyla birleştirilir."""
    if principal.is_customer:
        filters = replace(filters, customer_id=principal.user_id)
    shards = _shards(sessions)
    if len(shards) == 1:
        [(shard, session)] = shards.items()
        rows, total = LedgerRepository(session).list_entries(filters, page.offset, page.page_size)
        return Page[EntryOut].build([_entry_out(e, principal, shard) for e in rows], page.page, page.page_size, total)
    merged: list[tuple[JournalEntry, int]] = []
    total = 0
    for shard, session in shards.items():  # first offset+size of every shard, then one merge / sonra birleştir
        rows, count = LedgerRepository(session).list_entries(filters, 0, page.offset + page.page_size)
        merged += [(e, shard) for e in rows]
        total += count
    merged.sort(key=lambda r: (r[0].posted_at, str(r[0].id)), reverse=filters.descending)
    window = merged[page.offset: page.offset + page.page_size]
    return Page[EntryOut].build([_entry_out(e, principal, s) for e, s in window], page.page, page.page_size, total)


def get_entry(sessions: Sessions, principal: Principal, entry_id: uuid.UUID) -> EntryOut:
    for shard, session in _shards(sessions).items():
        repo = LedgerRepository(session)
        entry = repo.get_entry(entry_id)
        if entry is None:
            continue
        if principal.is_customer and not repo.entry_touches_customer(entry_id, principal.user_id):
            break
        return _entry_out(entry, principal, shard)
    raise NotFound("Journal entry")


def list_accounts(sessions: Sessions, filters: AccountFilters, page: PageParams) -> Page[LedgerAccountOut]:
    shards = _shards(sessions)
    rows: list[LedgerAccount] = []
    total = 0
    for session in shards.values():
        found, count = LedgerRepository(session).list_accounts(filters, 0 if len(shards) > 1 else page.offset,
                                                                page.offset + page.page_size if len(shards) > 1
                                                                else page.page_size)
        rows += list(found)
        total += count
    if len(shards) > 1:  # SYSTEM accounts exist in every shard: listed once per shard / her parçada listelenir
        rows = sorted(rows, key=lambda r: r.account_ref)[page.offset: page.offset + page.page_size]
    return Page[LedgerAccountOut].build([LedgerAccountOut.model_validate(r) for r in rows], page.page,
                                        page.page_size, total)


def account_balance(sessions: Sessions, principal: Principal, account_ref: str) -> AccountBalanceOut:
    for session in _shards(sessions).values():
        repo = LedgerRepository(session)
        account = repo.get_account(account_ref)
        if account is None or account_ref.startswith("SYSTEM:"):
            if account is not None:  # system accounts: shard 0's view / sistem hesapları: parça 0
                break
            continue
        if not principal.can_access_customer(account.customer_id):
            raise NotFound("Ledger account")
        debits, credits, entries = repo.account_totals(account.id)
        return AccountBalanceOut(account_ref=account.account_ref, currency=account.currency,
                                 balance=account.balance, total_debits=debits, total_credits=credits,
                                 entry_count=entries)
    session = next(iter(_shards(sessions).values()))
    repo = LedgerRepository(session)
    account = repo.get_account(account_ref)
    if account is None or not principal.can_access_customer(account.customer_id):
        raise NotFound("Ledger account")
    debits, credits, entries = repo.account_totals(account.id)
    return AccountBalanceOut(account_ref=account.account_ref, currency=account.currency, balance=account.balance,
                             total_debits=debits, total_credits=credits, entry_count=entries)


def _clearing(shards: dict[int, Session]) -> list[IntershardClearing]:
    """Mirrored clearing balances between every pair of shards (CREDIT-normal view: debit − credit).

    Her parça çifti arasındaki aynalı takas bakiyeleri."""
    balances: dict[tuple[int, int, str], Decimal] = {}
    for shard, session in shards.items():
        rows = session.execute(select(LedgerAccount.account_ref, LedgerAccount.balance, LedgerAccount.currency)
                               .where(LedgerAccount.account_ref.like("SYSTEM:INTERSHARD:%"))).all()
        for ref, balance, currency in rows:
            peer = int(ref.split(":")[2])
            balances[(shard, peer, currency)] = balance
    pairs = []
    for (shard, peer, currency), balance in sorted(balances.items()):
        if shard > peer:
            continue
        peer_balance = balances.get((peer, shard, currency), Decimal("0"))
        pairs.append(IntershardClearing(shard=shard, peer=peer, currency=currency, balance=balance,
                                        peer_balance=peer_balance, mirrored=balance + peer_balance == 0))
    for (shard, peer, currency), balance in sorted(balances.items()):  # only the higher side exists
        if shard > peer and (peer, shard, currency) not in balances:
            pairs.append(IntershardClearing(shard=peer, peer=shard, currency=currency, balance=Decimal("0"),
                                            peer_balance=balance, mirrored=balance == 0))
    return pairs


def trial_balance(sessions: Sessions) -> TrialBalanceOut:
    """INV-2 per currency over all shards, every shard balanced on its own, clearing mirrored (ADR-0015).

    INV-2 tüm parçalar üzerinden; her parça kendi içinde dengeli, takas aynalı."""
    shards = _shards(sessions)
    totals: dict[str, tuple[Decimal, Decimal]] = {}
    per_shard: list[ShardTrialBalance] = []
    entry_count = 0
    for shard, session in shards.items():
        repo = LedgerRepository(session)
        shard_totals = repo.totals_by_currency()
        count = repo.entry_count()
        entry_count += count
        per_shard.append(ShardTrialBalance(shard=shard, entry_count=count,
                                           balanced=all(d == c for d, c in shard_totals.values())))
        for currency, (debits, credits) in shard_totals.items():
            d0, c0 = totals.get(currency, (Decimal("0"), Decimal("0")))
            totals[currency] = (d0 + debits, c0 + credits)
    currencies = []
    for currency in sorted(SUPPORTED_CURRENCIES | set(totals)):
        debits, credits = totals.get(currency, (Decimal("0"), Decimal("0")))
        currencies.append(TrialBalanceCurrency(currency=currency, total_debits=debits, total_credits=credits,
                                               difference=debits - credits, balanced=debits == credits))
    clearing = _clearing(shards) if len(shards) > 1 else []
    return TrialBalanceOut(
        currencies=currencies,
        all_balanced=all(c.balanced for c in currencies) and all(s.balanced for s in per_shard)
        and all(p.mirrored for p in clearing),
        entry_count=entry_count,
        generated_at=datetime.now(UTC),
        shards=per_shard if len(shards) > 1 else [],
        intershard=clearing,
    )


def balances_report(sessions: Sessions, offset: int = 0, limit: int | None = None) -> BalancesOut:
    rows = []
    for shard, session in _shards(sessions).items():
        for r in LedgerRepository(session).balances_with_recomputed():
            if shard and str(r["account_ref"]).startswith("SYSTEM:"):
                # SYSTEM accounts exist in every shard: keep the refs unique. / Sistem hesapları her parçada var.
                r = {**r, "account_ref": f"{r['account_ref']}@{shard}"}
            rows.append(r)
    items = [
        BalanceItem(account_ref=r["account_ref"], customer_id=r["customer_id"], currency=r["currency"],
                    balance=r["balance"], computed_balance=r["computed_balance"],
                    matches=r["balance"] == r["computed_balance"])
        for r in rows
    ]
    mismatched = sum(1 for i in items if not i.matches)
    window = items[offset: offset + limit] if limit is not None else items[offset:]
    return BalancesOut(items=window, total=len(items), mismatched=mismatched)


def missing_references(sessions: Sessions, references: list[str]) -> list[str]:
    wanted = list(dict.fromkeys(references))
    found: set[str] = set()
    for session in _shards(sessions).values():
        found |= LedgerRepository(session).existing_references(wanted)
    return [r for r in wanted if r not in found]
