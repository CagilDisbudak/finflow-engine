"""Pure domain rules (no database). / Saf alan kuralları (veritabanı yok)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from finflow_common.events.schemas import Direction, EntryType
from hypothesis import given
from hypothesis import strategies as st

from ledger_service.domain.posting import (
    AccountState,
    EntrySpec,
    FailureCode,
    LineSpec,
    PostingRejected,
    UnknownAccount,
    balance_delta,
    content_key,
    plan_posting,
    reversal_lines,
    totals,
    truncate_description,
    validate_entry,
)

D, C = Direction.DEBIT, Direction.CREDIT


def _spec(lines, *, currency="USD", reference="PAY-1", entry_type=EntryType.TRANSFER, **kw) -> EntrySpec:
    return EntrySpec(reference=reference, entry_type=entry_type, currency=currency,
                     lines=tuple(LineSpec(r, d, Decimal(a) if isinstance(a, str) else a) for r, d, a in lines), **kw)


def _acc(ref, side=C, balance="0", allow_negative=False, currency="USD") -> AccountState:
    return AccountState(ref, side, allow_negative, Decimal(balance), currency)


# ------------------------------------------------------------------------------------- validation
def test_valid_entry_passes():
    validate_entry(_spec([("a", D, "10.00"), ("b", C, "10.00")]))
    validate_entry(_spec([("a", D, "10.00"), ("b", C, "4.00"), ("c", C, "6.00")]))


@pytest.mark.parametrize(
    ("lines", "code"),
    [
        ([("a", D, "10.00")], FailureCode.TOO_FEW_LINES),
        ([], FailureCode.TOO_FEW_LINES),
        ([("a", D, "10.00"), ("b", C, "9.99")], FailureCode.UNBALANCED_ENTRY),
        ([("a", D, "10.00"), ("b", D, "10.00")], FailureCode.UNBALANCED_ENTRY),
        ([("a", D, "0"), ("b", C, "0")], FailureCode.INVALID_AMOUNT),
        ([("a", D, "-5.00"), ("b", C, "-5.00")], FailureCode.INVALID_AMOUNT),
        ([("a", D, "1.001"), ("b", C, "1.001")], FailureCode.INVALID_AMOUNT),
        ([("a", D, "1000000000.01"), ("b", C, "1000000000.01")], FailureCode.INVALID_AMOUNT),
        ([("a", D, Decimal("NaN")), ("b", C, "1.00")], FailureCode.INVALID_AMOUNT),
        ([("a", D, 1.5), ("b", C, "1.50")], FailureCode.INVALID_AMOUNT),
        ([("", D, "1.00"), ("b", C, "1.00")], FailureCode.INVALID_ENTRY),
        ([("x" * 65, D, "1.00"), ("b", C, "1.00")], FailureCode.INVALID_ENTRY),
        ([("a", "SIDEWAYS", "1.00"), ("b", C, "1.00")], FailureCode.INVALID_ENTRY),
    ],
)
def test_invalid_lines_rejected(lines, code):
    with pytest.raises(PostingRejected) as err:
        validate_entry(_spec(lines))
    assert err.value.code is code


@pytest.mark.parametrize(
    ("kwargs", "code"),
    [
        ({"reference": ""}, FailureCode.INVALID_ENTRY),
        ({"reference": " PAY-1"}, FailureCode.INVALID_ENTRY),
        ({"reference": "R" * 101}, FailureCode.INVALID_ENTRY),
        ({"currency": "XXX"}, FailureCode.CURRENCY_MISMATCH),
        ({"currency": "usd"}, FailureCode.CURRENCY_MISMATCH),
        ({"entry_type": "LOAN"}, FailureCode.INVALID_ENTRY),
    ],
)
def test_invalid_header_rejected(kwargs, code):
    with pytest.raises(PostingRejected) as err:
        validate_entry(_spec([("a", D, "1.00"), ("b", C, "1.00")], **kwargs))
    assert err.value.code is code


def test_unbalanced_details_are_strings():
    with pytest.raises(PostingRejected) as err:
        validate_entry(_spec([("a", D, "10.00"), ("b", C, "5.00")]))
    assert err.value.details == {"currency": "USD", "total_debits": "10.00", "total_credits": "5.00"}
    assert "UNBALANCED_ENTRY" in str(err.value)


# ------------------------------------------------------------------------------- balance arithmetic
def test_balance_delta_convention():
    # CREDIT-normal (customer liability): credits − debits. / Alacak yönlü: alacak − borç.
    assert balance_delta(C, C, Decimal("5")) == Decimal("5")
    assert balance_delta(C, D, Decimal("5")) == Decimal("-5")
    # DEBIT-normal (cash asset): debits − credits. / Borç yönlü: borç − alacak.
    assert balance_delta(D, D, Decimal("5")) == Decimal("5")
    assert balance_delta(D, C, Decimal("5")) == Decimal("-5")
    assert balance_delta("CREDIT", "CREDIT", Decimal("1")) == Decimal("1")


def test_totals():
    lines = _spec([("a", D, "3.00"), ("b", C, "1.00"), ("c", C, "2.00")]).lines
    assert totals(lines) == (Decimal("3.00"), Decimal("3.00"))


def test_plan_deposit_and_running_balances():
    accounts = {"cash": _acc("cash", D, "0", True), "cust": _acc("cust", C, "10.00")}
    plan = plan_posting(accounts, "USD", _spec([("cash", D, "5.00"), ("cust", C, "5.00")]).lines)
    assert plan.balance_after == (Decimal("5.00"), Decimal("15.00"))
    assert plan.final_balances == {"cash": Decimal("5.00"), "cust": Decimal("15.00")}


def test_plan_same_account_twice_uses_running_balance():
    accounts = {"a": _acc("a", C, "10.00"), "b": _acc("b", C, "0")}
    lines = _spec([("a", D, "4.00"), ("a", D, "6.00"), ("b", C, "10.00")]).lines
    plan = plan_posting(accounts, "USD", lines)
    assert plan.balance_after == (Decimal("6.00"), Decimal("0.00"), Decimal("10.00"))
    assert plan.final_balances["a"] == Decimal("0")


def test_plan_insufficient_funds():
    accounts = {"a": _acc("a", C, "10.00"), "b": _acc("b", C, "0")}
    with pytest.raises(PostingRejected) as err:
        plan_posting(accounts, "USD", _spec([("a", D, "10.01"), ("b", C, "10.01")]).lines)
    assert err.value.code is FailureCode.INSUFFICIENT_FUNDS
    assert err.value.details["balance_after"] == "-0.01"


def test_plan_allows_negative_when_permitted():
    accounts = {"a": _acc("a", C, "0", allow_negative=True), "b": _acc("b", C, "0")}
    plan = plan_posting(accounts, "USD", _spec([("a", D, "50.00"), ("b", C, "50.00")]).lines)
    assert plan.final_balances["a"] == Decimal("-50.00")


def test_plan_currency_mismatch_and_unknown():
    accounts = {"a": _acc("a", C, "100", currency="EUR"), "b": _acc("b", C, "0")}
    with pytest.raises(PostingRejected) as err:
        plan_posting(accounts, "USD", _spec([("a", D, "1.00"), ("b", C, "1.00")]).lines)
    assert err.value.code is FailureCode.CURRENCY_MISMATCH
    with pytest.raises(UnknownAccount) as unknown:
        plan_posting({"a": _acc("a")}, "USD", _spec([("a", D, "1.00"), ("zz", C, "1.00")]).lines)
    assert unknown.value.refs == ["zz"] and unknown.value.code is FailureCode.UNKNOWN_ACCOUNT


# ------------------------------------------------------------------------------ reversal / identity
def test_reversal_lines_mirror_directions():
    lines = _spec([("a", D, "1.00"), ("b", C, "1.00")]).lines
    mirrored = reversal_lines(lines)
    assert [(line.account_ref, line.direction) for line in mirrored] == [("a", C), ("b", D)]
    assert reversal_lines(mirrored) == tuple(LineSpec(x.account_ref, Direction(x.direction), x.amount) for x in lines)


def test_content_key_ignores_line_order_and_scale():
    pid = uuid.uuid4()
    first = _spec([("a", D, "1.00"), ("b", C, "1.00")]).lines
    second = _spec([("b", C, "1.0000"), ("a", D, "1")]).lines
    assert content_key("TRANSFER", "USD", pid, first) == content_key(EntryType.TRANSFER, "USD", str(pid), second)
    assert content_key("TRANSFER", "USD", pid, first) != content_key("DEPOSIT", "USD", pid, first)
    assert content_key("TRANSFER", "USD", pid, first) != content_key("TRANSFER", "USD", uuid.uuid4(), first)
    other = _spec([("a", D, "2.00"), ("b", C, "2.00")]).lines
    assert content_key("TRANSFER", "USD", None, first) != content_key("TRANSFER", "USD", None, other)


def test_account_refs_are_distinct_in_order():
    spec = _spec([("b", D, "1.00"), ("a", C, "0.50"), ("b", C, "0.50")])
    assert spec.account_refs == ["b", "a"]


def test_truncate_description():
    assert truncate_description(None) is None
    assert truncate_description("   ") is None
    assert truncate_description(" rent ") == "rent"
    assert len(truncate_description("x" * 900)) == 500


@given(
    amounts=st.lists(st.decimals(min_value=Decimal("0.01"), max_value=Decimal("100000"), places=2), min_size=1,
                     max_size=6),
)
def test_property_balanced_entries_net_to_zero_and_reversal_restores(amounts):
    """Σ deltas over a balanced entry is zero for same-side accounts; reversal restores every balance.

    Dengeli kaydın tersi tüm bakiyeleri eski haline getirir.
    """
    total = sum(amounts, Decimal("0"))
    lines = [LineSpec("src", D, total)] + [LineSpec(f"dst{i}", C, a) for i, a in enumerate(amounts)]
    validate_entry(EntrySpec("R", EntryType.TRANSFER, "USD", tuple(lines)))
    accounts = {"src": _acc("src", C, str(total))} | {f"dst{i}": _acc(f"dst{i}") for i in range(len(amounts))}
    plan = plan_posting(accounts, "USD", lines)
    assert sum(plan.final_balances.values(), Decimal("0")) == total  # liabilities conserved
    after = {ref: AccountState(ref, s.normal_side, s.allow_negative, plan.final_balances[ref], s.currency)
             for ref, s in accounts.items()}
    back = plan_posting(after, "USD", reversal_lines(lines))
    assert back.final_balances == {ref: s.balance for ref, s in accounts.items()}
