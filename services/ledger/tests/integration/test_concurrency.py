"""Concurrent postings on real PostgreSQL: row locks ordered by id, no overdraft, no deadlock.

Gerçek PostgreSQL üzerinde eşzamanlı kayıtlar: id sırasıyla satır kilitleri, eksi bakiye yok, deadlock yok.
"""

from __future__ import annotations

import threading
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from ledger_service.domain.posting import EntrySpec, FailureCode, LineSpec, PostingRejected
from ledger_service.models import JournalEntry, JournalLine, LedgerAccount
from ledger_service.repositories import LedgerRepository
from ledger_service.services.posting import post_entry, post_reversal

pytestmark = pytest.mark.slow


def _run_concurrently(n: int, target) -> list:
    barrier = threading.Barrier(n)
    results: list = [None] * n

    def runner(i: int) -> None:
        barrier.wait()
        try:
            results[i] = target(i)
        except Exception as exc:  # noqa: BLE001 - recorded and asserted by the test
            results[i] = exc

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not any(t.is_alive() for t in threads), "posting threads hung (deadlock?)"
    return results


def _withdrawal(ref: str, account: str, amount: str) -> EntrySpec:
    return EntrySpec(reference=ref, entry_type="WITHDRAWAL", currency="USD", payment_id=uuid.uuid4(),
                     lines=(LineSpec(account, "DEBIT", Decimal(amount)),
                            LineSpec("SYSTEM:CASH:USD", "CREDIT", Decimal(amount))))


def test_concurrent_withdrawals_never_overdraw(ledger, session_factory):
    """30 threads withdraw 70.00 from 1000.00 at once → exactly 14 succeed, final balance 20.00.

    30 thread aynı anda 1000.00'dan 70.00 çeker → tam 14 başarılı, son bakiye 20.00.
    """
    account, _ = ledger.open_account()
    ledger.deposit(account, "1000.00")
    threads, amount = 30, "70.00"
    stop = threading.Event()
    observed: list[Decimal] = []

    def observer() -> None:  # samples committed balances while the race is running
        while not stop.is_set():
            observed.append(ledger.balance(account))

    watcher = threading.Thread(target=observer)
    watcher.start()

    def withdraw(i: int):
        with session_factory.begin() as s:
            return post_entry(s, _withdrawal(f"W-{uuid.uuid4()}-{i}", account, amount))

    try:
        results = _run_concurrently(threads, withdraw)
    finally:
        stop.set()
        watcher.join()

    errors = [r for r in results if isinstance(r, Exception)]
    unexpected = [e for e in errors
                  if not (isinstance(e, PostingRejected) and e.code is FailureCode.INSUFFICIENT_FUNDS)]
    assert unexpected == []
    successes = [r for r in results if not isinstance(r, Exception)]
    assert len(successes) == 14 and len(errors) == 16
    assert ledger.balance(account) == Decimal("20.00")
    assert observed and min(observed) >= 0
    with session_factory() as s:
        acc = LedgerRepository(s).get_account(account)
        after = s.execute(select(JournalLine.balance_after).where(JournalLine.ledger_account_id == acc.id)).scalars()
        assert min(after) >= 0  # no committed line ever left the account negative
        assert acc.version == 15  # 1 deposit + 14 withdrawals
        computed = {r["account_ref"]: r for r in LedgerRepository(s).balances_with_recomputed()}[account]
        assert computed["computed_balance"] == computed["balance"] == Decimal("20.00")


def test_opposite_transfers_do_not_deadlock(ledger, session_factory):
    """A→B and B→A at the same time: ordered locking means no deadlock and conserved totals."""
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ledger.deposit(a, "500.00")
    ledger.deposit(b, "500.00")

    def transfer(i: int):
        src, dst = (a, b) if i % 2 == 0 else (b, a)
        spec = EntrySpec(reference=f"X-{uuid.uuid4()}", entry_type="TRANSFER", currency="USD",
                         payment_id=uuid.uuid4(),
                         lines=(LineSpec(src, "DEBIT", Decimal("10.00")), LineSpec(dst, "CREDIT", Decimal("10.00"))))
        with session_factory.begin() as s:
            return post_entry(s, spec)

    results = _run_concurrently(24, transfer)
    assert [r for r in results if isinstance(r, Exception)] == []
    assert ledger.balance(a) == ledger.balance(b) == Decimal("500.00")


def test_concurrent_duplicate_reference_posts_once(ledger, session_factory):
    account, _ = ledger.open_account()
    ref, pid = f"PAY-{uuid.uuid4()}", uuid.uuid4()
    spec = EntrySpec(reference=ref, entry_type="DEPOSIT", currency="USD", payment_id=pid,
                     lines=(LineSpec("SYSTEM:CASH:USD", "DEBIT", Decimal("9.00")),
                            LineSpec(account, "CREDIT", Decimal("9.00"))))

    def post(_: int):
        with session_factory.begin() as s:
            return post_entry(s, spec)

    results = _run_concurrently(12, post)
    assert [r for r in results if isinstance(r, Exception)] == []
    assert len({r.entry_id for r in results}) == 1
    assert sum(1 for r in results if not r.replayed) == 1
    assert ledger.balance(account) == Decimal("9.00")
    with session_factory() as s:
        assert s.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.reference == ref)).scalar_one() == 1


def test_concurrent_reversals_reverse_once(ledger, session_factory):
    account, _ = ledger.open_account()
    original = ledger.deposit(account, "15.00")

    def reverse(i: int):
        with session_factory.begin() as s:
            return post_reversal(s, reference=f"REV-{uuid.uuid4()}-{i}", original_reference=original.reference)

    results = _run_concurrently(10, reverse)
    assert [r for r in results if isinstance(r, Exception)] == []
    assert len({r.entry_id for r in results}) == 1
    assert ledger.balance(account) == Decimal("0")
    with session_factory() as s:
        acc = s.execute(select(LedgerAccount).where(LedgerAccount.account_ref == account)).scalar_one()
        assert acc.balance == Decimal("0")
