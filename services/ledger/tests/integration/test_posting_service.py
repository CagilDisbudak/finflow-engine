"""Posting and reversal application service against real PostgreSQL.

Gerçek PostgreSQL üzerinde kayıt ve ters kayıt uygulama servisi.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from finflow_common.events.schemas import Direction, EntryType
from sqlalchemy import func, select

from ledger_service.domain.posting import EntrySpec, FailureCode, LineSpec, PostingRejected, UnknownAccount
from ledger_service.models import JournalEntry, JournalLine, LedgerAccount
from ledger_service.repositories import LedgerRepository
from ledger_service.services.accounts import ensure_system_cash_account, open_customer_account
from ledger_service.services.posting import post_entry, post_reversal


def _count_entries(session_factory, reference: str) -> int:
    with session_factory() as s:
        return s.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.reference == reference)).scalar_one()


# ----------------------------------------------------------------------------------------- posting
def test_deposit_happy_path(ledger, session_factory):
    acct, customer = ledger.open_account()
    result = ledger.deposit(acct, "250.00", reference=f"PAY-{uuid.uuid4()}")
    assert not result.replayed and result.entry_type is EntryType.DEPOSIT
    assert result.posted_at is not None
    cash, cust = result.lines
    assert (cash.account_ref, cash.direction, cash.customer_id) == ("SYSTEM:CASH:USD", Direction.DEBIT, None)
    assert (cust.account_ref, cust.direction, cust.customer_id) == (acct, Direction.CREDIT, customer)
    assert cust.balance_after == Decimal("250.00")
    assert ledger.balance(acct) == Decimal("250.00")
    with session_factory() as s:
        entry = LedgerRepository(s).get_entry(result.entry_id)
        assert [line.line_no for line in entry.lines] == [1, 2]
        assert all(line.currency == "USD" for line in entry.lines)
        account = LedgerRepository(s).get_account(acct)
        assert account.version == 1


def test_transfer_withdrawal_and_balances(ledger):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ledger.deposit(a, "100.00")
    ledger.transfer(a, b, "30.50")
    ledger.withdraw(b, "10.25")
    assert ledger.balance(a) == Decimal("69.50")
    assert ledger.balance(b) == Decimal("20.25")


def test_idempotent_repost_replays_without_new_entry(ledger, session_factory):
    acct, _ = ledger.open_account()
    ref, pid = f"PAY-{uuid.uuid4()}", uuid.uuid4()
    first = ledger.deposit(acct, "40.00", reference=ref, payment_id=pid)
    again = ledger.deposit(acct, "40.00", reference=ref, payment_id=pid)
    assert again.replayed and again.entry_id == first.entry_id
    assert [line.balance_after for line in again.lines] == [line.balance_after for line in first.lines]
    assert ledger.balance(acct) == Decimal("40.00")
    assert _count_entries(session_factory, ref) == 1


def test_repost_with_reordered_lines_is_still_a_replay(ledger):
    acct, _ = ledger.open_account()
    ref, pid = f"PAY-{uuid.uuid4()}", uuid.uuid4()
    first = ledger.deposit(acct, "5.00", reference=ref, payment_id=pid)
    again = ledger.post("DEPOSIT", [(acct, "CREDIT", "5.00"), ("SYSTEM:CASH:USD", "DEBIT", "5.00")],
                        reference=ref, payment_id=pid)
    assert again.replayed and again.entry_id == first.entry_id


@pytest.mark.parametrize("change", ["amount", "account", "type", "payment"])
def test_reference_conflict_on_different_content(ledger, change):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ref, pid = f"PAY-{uuid.uuid4()}", uuid.uuid4()
    ledger.deposit(a, "10.00", reference=ref, payment_id=pid)
    kwargs = {"reference": ref, "payment_id": pid}
    with pytest.raises(PostingRejected) as err:
        if change == "amount":
            ledger.deposit(a, "11.00", **kwargs)
        elif change == "account":
            ledger.deposit(b, "10.00", **kwargs)
        elif change == "type":
            ledger.post("TRANSFER", [("SYSTEM:CASH:USD", "DEBIT", "10.00"), (a, "CREDIT", "10.00")], **kwargs)
        else:
            ledger.deposit(a, "10.00", reference=ref, payment_id=uuid.uuid4())
    assert err.value.code is FailureCode.REFERENCE_CONFLICT
    assert ledger.balance(a) == Decimal("10.00")


def test_unbalanced_rejected_by_service_and_nothing_written(ledger, session_factory):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ref = f"PAY-{uuid.uuid4()}"
    with pytest.raises(PostingRejected) as err:
        ledger.post("TRANSFER", [(a, "DEBIT", "10.00"), (b, "CREDIT", "9.99")], reference=ref)
    assert err.value.code is FailureCode.UNBALANCED_ENTRY
    assert _count_entries(session_factory, ref) == 0


def test_insufficient_funds_rejected_atomically(ledger, session_factory):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ledger.deposit(a, "50.00")
    ref = f"PAY-{uuid.uuid4()}"
    with pytest.raises(PostingRejected) as err:
        ledger.transfer(a, b, "50.01", reference=ref)
    assert err.value.code is FailureCode.INSUFFICIENT_FUNDS
    assert err.value.details["account_ref"] == a
    assert (ledger.balance(a), ledger.balance(b)) == (Decimal("50.00"), Decimal("0"))
    assert _count_entries(session_factory, ref) == 0
    ledger.transfer(a, b, "50.00")  # exactly the balance is fine / tam bakiye kadar geçerli
    assert ledger.balance(a) == Decimal("0")


def test_overdraft_account_may_go_negative(ledger):
    a, _ = ledger.open_account(overdraft=Decimal("100"))
    b, _ = ledger.open_account()
    ledger.transfer(a, b, "75.00")
    assert ledger.balance(a) == Decimal("-75.00")


def test_currency_mismatch_rejected(ledger):
    usd, _ = ledger.open_account("USD")
    eur, _ = ledger.open_account("EUR")
    ledger.deposit(usd, "10.00")
    with pytest.raises(PostingRejected) as err:
        ledger.transfer(usd, eur, "1.00")
    assert err.value.code is FailureCode.CURRENCY_MISMATCH


def test_unknown_account_raises_unknown_account(ledger, session_factory):
    a, _ = ledger.open_account()
    ghost = str(uuid.uuid4())
    ref = f"PAY-{uuid.uuid4()}"
    with pytest.raises(UnknownAccount) as err:
        ledger.deposit(ghost, "1.00", reference=ref)
    assert err.value.refs == [ghost]
    assert _count_entries(session_factory, ref) == 0
    assert ledger.balance(a) == Decimal("0")


def test_description_truncated_and_correlation_stored(ledger, session_factory):
    acct, _ = ledger.open_account()
    spec = EntrySpec(reference=f"PAY-{uuid.uuid4()}", entry_type=EntryType.DEPOSIT, currency="USD",
                     lines=(LineSpec("SYSTEM:CASH:USD", Direction.DEBIT, Decimal("1.00")),
                            LineSpec(acct, Direction.CREDIT, Decimal("1.00"))),
                     description="d" * 700, correlation_id="c" * 80)
    with session_factory.begin() as s:
        result = post_entry(s, spec)
    with session_factory() as s:
        entry = s.get(JournalEntry, result.entry_id)
        assert len(entry.description) == 500 and len(entry.correlation_id) == 64


def test_open_account_is_idempotent(session_factory):
    account_id, customer_id = uuid.uuid4(), uuid.uuid4()
    with session_factory.begin() as s:
        assert open_customer_account(s, account_id=account_id, customer_id=customer_id, currency="GBP",
                                     overdraft_limit=Decimal("25")) is True
        assert open_customer_account(s, account_id=account_id, customer_id=customer_id, currency="GBP") is False
        assert ensure_system_cash_account(s, "USD") is False
    with session_factory() as s:
        row = s.execute(select(LedgerAccount).where(LedgerAccount.account_ref == str(account_id))).scalar_one()
        assert (row.account_class, row.normal_side, row.currency, row.allow_negative, row.balance) == (
            "LIABILITY", "CREDIT", "GBP", True, Decimal("0"))


# ---------------------------------------------------------------------------------------- reversal
def _reverse(session_factory, original_reference: str, reference: str | None = None, **kw):
    with session_factory.begin() as s:
        return post_reversal(s, reference=reference or f"REV-{uuid.uuid4()}", original_reference=original_reference,
                             **kw)


def test_reversal_mirrors_lines_and_restores_balances(ledger, session_factory):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ledger.deposit(a, "100.00")
    pid = uuid.uuid4()
    original = ledger.transfer(a, b, "60.00", reference=f"PAY-{pid}", payment_id=pid)
    rev = _reverse(session_factory, original.reference, f"REV-{pid}", payment_id=pid, reason="operator request")
    assert not rev.replayed and rev.entry_type is EntryType.REVERSAL
    assert rev.reverses_reference == original.reference and rev.payment_id == pid
    assert [(line.account_ref, line.direction) for line in rev.lines] == [(a, Direction.CREDIT),
                                                                          (b, Direction.DEBIT)]
    assert (ledger.balance(a), ledger.balance(b)) == (Decimal("100.00"), Decimal("0"))
    with session_factory() as s:
        repo = LedgerRepository(s)
        stored = repo.get_entry(rev.entry_id)
        assert stored.reverses_entry_id == original.entry_id and stored.description == "operator request"
        assert repo.get_entry(original.entry_id).reversed_by.id == rev.entry_id


def test_double_reversal_is_idempotent(ledger, session_factory):
    """INV-5: the same reversal command twice, or a second reversal reference, never posts again."""
    acct, _ = ledger.open_account()
    original = ledger.deposit(acct, "20.00")
    ref = f"REV-{uuid.uuid4()}"
    first = _reverse(session_factory, original.reference, ref)
    again = _reverse(session_factory, original.reference, ref)
    other_ref = _reverse(session_factory, original.reference)  # different reference, same original
    assert again.replayed and again.entry_id == first.entry_id
    assert other_ref.replayed and other_ref.entry_id == first.entry_id and other_ref.reference == ref
    assert again.reverses_reference == original.reference
    assert ledger.balance(acct) == Decimal("0")
    with session_factory() as s:
        assert s.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.reverses_entry_id == original.entry_id)).scalar_one() == 1


def test_reversal_original_not_found(session_factory):
    with pytest.raises(PostingRejected) as err:
        _reverse(session_factory, f"PAY-{uuid.uuid4()}")
    assert err.value.code is FailureCode.ORIGINAL_NOT_FOUND


def test_reversal_reference_conflict(ledger, session_factory):
    acct, _ = ledger.open_account()
    original = ledger.deposit(acct, "5.00")
    unrelated = ledger.deposit(acct, "1.00")
    with pytest.raises(PostingRejected) as err:
        _reverse(session_factory, original.reference, unrelated.reference)
    assert err.value.code is FailureCode.REFERENCE_CONFLICT


def test_reversal_of_a_reversal_rejected(ledger, session_factory):
    acct, _ = ledger.open_account()
    original = ledger.deposit(acct, "5.00")
    rev = _reverse(session_factory, original.reference)
    with pytest.raises(PostingRejected) as err:
        _reverse(session_factory, rev.reference)
    assert err.value.code is FailureCode.INVALID_REVERSAL


def test_reversal_insufficient_funds(ledger, session_factory):
    """Reversing a deposit whose money was already spent would overdraw the account → rejected."""
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    deposit = ledger.deposit(a, "30.00")
    ledger.transfer(a, b, "25.00")
    with pytest.raises(PostingRejected) as err:
        _reverse(session_factory, deposit.reference)
    assert err.value.code is FailureCode.INSUFFICIENT_FUNDS
    assert ledger.balance(a) == Decimal("5.00")


def test_reversal_invalid_reference(session_factory):
    for bad in ("", "R" * 101):
        with pytest.raises(PostingRejected) as err, session_factory.begin() as s:
            post_reversal(s, reference=bad, original_reference="PAY-x")
        assert err.value.code is FailureCode.INVALID_ENTRY


def test_stored_balances_equal_recomputed(ledger, session_factory):
    a, _ = ledger.open_account()
    b, _ = ledger.open_account()
    ledger.deposit(a, "10.00")
    ledger.transfer(a, b, "4.00")
    with session_factory() as s:
        rows = {r["account_ref"]: r for r in LedgerRepository(s).balances_with_recomputed()}
        lines = s.execute(select(func.count()).select_from(JournalLine)).scalar_one()
    assert lines > 0
    for ref in (a, b, "SYSTEM:CASH:USD"):
        assert rows[ref]["balance"] == rows[ref]["computed_balance"]


def test_post_entry_rejects_reversal_type(ledger):
    """REVERSAL entries need ``reverses_entry_id`` → only ``post_reversal`` may create them."""
    acct, _ = ledger.open_account()
    with pytest.raises(PostingRejected) as err:
        ledger.post("REVERSAL", [("SYSTEM:CASH:USD", "DEBIT", "1.00"), (acct, "CREDIT", "1.00")])
    assert err.value.code is FailureCode.INVALID_ENTRY
