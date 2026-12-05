"""Property-based test (Hypothesis) of the ledger invariants on real PostgreSQL.

Gerçek PostgreSQL üzerinde defter değişmezlerinin özellik tabanlı testi (Hypothesis).

Random sequences of deposits, withdrawals, transfers, idempotent re-posts and reversals must keep:
* INV-1/INV-2: Σdebits = Σcredits per currency (globally and per entry),
* stored balance = balance recomputed from journal lines, for every account,
* INV-12: no non-negative account below zero,
* every outcome (posted / replayed / rejected code) equal to an independent in-memory model.
Rastgele işlem dizileri yukarıdaki değişmezleri ve bağımsız bir bellek içi modelle aynı sonuçları korumalıdır.
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass, field
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import case, func, select

from ledger_service.domain.posting import FailureCode, PostingRejected
from ledger_service.models import JournalEntry, JournalLine, LedgerAccount
from ledger_service.repositories import LedgerRepository
from ledger_service.services.posting import post_reversal
from tests.conftest import LedgerFixtures

pytestmark = pytest.mark.slow

ZERO = Decimal("0")
# (currency, allow_negative) of the customer accounts created for every example.
ACCOUNTS = [("USD", False), ("USD", True), ("EUR", False)]
amounts = st.decimals(min_value=Decimal("0.01"), max_value=Decimal("300.00"), places=2)
idx = st.integers(min_value=0, max_value=len(ACCOUNTS) - 1)
operations = st.lists(
    st.one_of(
        st.tuples(st.just("deposit"), idx, amounts),
        st.tuples(st.just("withdraw"), idx, amounts),
        st.tuples(st.just("transfer"), idx, idx, amounts),
        st.tuples(st.just("reverse"), st.integers(min_value=0, max_value=30)),
        st.tuples(st.just("repost"), st.integers(min_value=0, max_value=30)),
    ),
    min_size=1,
    max_size=25,
)


@dataclass
class Model:
    """Independent reference model of balances. / Bakiyelerin bağımsız referans modeli."""

    refs: list[str]
    balances: dict[str, Decimal]
    cash: dict[str, Decimal]
    posted: list[dict] = field(default_factory=list)  # forward entries: reference, kind, lines, reversed

    def apply(self, lines: list[tuple[str, str, Decimal]], currency: str) -> str | None:
        """Return None if the posting is valid, else the expected failure code."""
        new = dict(self.balances)
        new_cash = dict(self.cash)
        for ref, direction, amount in lines:
            if ref.startswith("SYSTEM:CASH:"):
                new_cash[currency] += amount if direction == "DEBIT" else -amount
            else:
                new[ref] += amount if direction == "CREDIT" else -amount
        for ref, value in new.items():
            if value < ZERO and not ACCOUNTS[self.refs.index(ref)][1]:
                return FailureCode.INSUFFICIENT_FUNDS
        self.balances, self.cash = new, new_cash
        return None


def _cash_balances(session_factory) -> dict[str, Decimal]:
    with session_factory() as s:
        rows = s.execute(select(LedgerAccount.currency, LedgerAccount.balance).where(
            LedgerAccount.account_ref.like("SYSTEM:CASH:%"))).all()
    return dict(rows)


def _assert_global_invariants(session_factory) -> None:
    with session_factory() as s:
        totals = s.execute(
            select(JournalLine.currency,
                   func.sum(case((JournalLine.direction == "DEBIT", JournalLine.amount), else_=ZERO)),
                   func.sum(case((JournalLine.direction == "CREDIT", JournalLine.amount), else_=ZERO)))
            .group_by(JournalLine.currency)
        ).all()
        for currency, debits, credits in totals:
            assert debits == credits, f"trial balance broken for {currency}"
        unbalanced_entries = s.execute(
            select(JournalLine.entry_id)
            .group_by(JournalLine.entry_id)
            .having(func.sum(case((JournalLine.direction == "DEBIT", JournalLine.amount), else_=-JournalLine.amount))
                    != 0)
        ).all()
        assert unbalanced_entries == []
        for row in LedgerRepository(s).balances_with_recomputed():
            assert row["balance"] == row["computed_balance"], row["account_ref"]
            assert row["allow_negative"] or row["balance"] >= 0, row["account_ref"]


@settings(
    max_examples=int(os.getenv("LEDGER_HYPOTHESIS_EXAMPLES", "40")),
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ops=operations)
def test_random_operation_sequences_preserve_invariants(session_factory, ops):
    ledger = LedgerFixtures(session_factory)
    refs = [ledger.open_account(cur, overdraft=Decimal("500") if neg else ZERO)[0] for cur, neg in ACCOUNTS]
    model = Model(refs=refs, balances=dict.fromkeys(refs, ZERO), cash=_cash_balances(session_factory))
    initial_cash = dict(model.cash)

    def post(kind: str, lines: list[tuple[str, str, Decimal]], currency: str, reference: str, payment_id):
        try:
            result = ledger.post(kind, [(r, d, str(a)) for r, d, a in lines], currency=currency,
                                 reference=reference, payment_id=payment_id)
        except PostingRejected as exc:
            return exc.code, None
        return None, result

    for op in ops:
        kind = op[0]
        if kind in {"deposit", "withdraw", "transfer"}:
            if kind == "transfer":
                _, i, j, amount = op
                src, dst = refs[i], refs[j]
                if ACCOUNTS[i][0] != ACCOUNTS[j][0]:
                    expected, currency, lines = FailureCode.CURRENCY_MISMATCH, ACCOUNTS[i][0], [
                        (src, "DEBIT", amount), (dst, "CREDIT", amount)]
                else:
                    currency = ACCOUNTS[i][0]
                    lines = [(src, "DEBIT", amount), (dst, "CREDIT", amount)]
                    expected = model.apply(lines, currency)
                entry_type = "TRANSFER"
            else:
                _, i, amount = op
                currency = ACCOUNTS[i][0]
                cash = f"SYSTEM:CASH:{currency}"
                lines = ([(cash, "DEBIT", amount), (refs[i], "CREDIT", amount)] if kind == "deposit"
                         else [(refs[i], "DEBIT", amount), (cash, "CREDIT", amount)])
                entry_type = "DEPOSIT" if kind == "deposit" else "WITHDRAWAL"
                expected = model.apply(lines, currency)
            reference, payment_id = f"PAY-{uuid.uuid4()}", uuid.uuid4()
            code, result = post(entry_type, lines, currency, reference, payment_id)
            assert code == expected, (op, code, expected)
            if result is not None:
                assert not result.replayed
                model.posted.append({"reference": reference, "type": entry_type, "lines": lines,
                                     "currency": currency, "payment_id": payment_id, "reversed": False})
        elif kind == "repost":
            if not model.posted:
                continue
            entry = model.posted[op[1] % len(model.posted)]
            code, result = post(entry["type"], entry["lines"], entry["currency"], entry["reference"],
                                entry["payment_id"])
            assert code is None and result.replayed  # idempotent: no balance change
        else:  # reverse
            if not model.posted:
                continue
            entry = model.posted[op[1] % len(model.posted)]
            mirrored = [(r, "CREDIT" if d == "DEBIT" else "DEBIT", a) for r, d, a in entry["lines"]]
            expected = None if entry["reversed"] else model.apply(mirrored, entry["currency"])
            try:
                with session_factory.begin() as s:
                    result = post_reversal(s, reference=f"REV-{uuid.uuid4()}", original_reference=entry["reference"])
                code = None
            except PostingRejected as exc:
                code, result = exc.code, None
            assert code == expected, (op, code, expected)
            if result is not None:
                assert result.replayed == entry["reversed"]
                entry["reversed"] = True

    # Per-example state matches the model. / Örnek durumu modelle eşleşir.
    for ref in refs:
        assert ledger.balance(ref) == model.balances[ref]
    cash_now = _cash_balances(session_factory)
    for currency in ("USD", "EUR"):
        assert cash_now[currency] - initial_cash[currency] == model.cash[currency] - initial_cash[currency]
    with session_factory() as s:
        assert s.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.reference.in_([e["reference"] for e in model.posted] or ["-"]))).scalar_one() == len(
            model.posted)
    _assert_global_invariants(session_factory)
