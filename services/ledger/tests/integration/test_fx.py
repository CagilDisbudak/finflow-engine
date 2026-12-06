"""Cross-currency entries and FX revaluation against real PostgreSQL (triggers included).

Gerçek PostgreSQL üzerinde dövizli kayıtlar ve kur değerlemesi (tetikleyiciler dahil).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from finflow_common import fx
from finflow_common.events.schemas import Direction, EntryType
from sqlalchemy import select, text

from ledger_service.domain.posting import EntrySpec, FailureCode, LineSpec, PostingRejected
from ledger_service.models import FxRevaluationRun, JournalLine
from ledger_service.services import fx_revaluation
from ledger_service.services.posting import post_entry, post_reversal

D, C = Direction.DEBIT, Direction.CREDIT
RATES = fx.validate_rates(fx.DEFAULT_MID_RATES)


def _fx_transfer_lines(src: str, dst: str, quote: fx.FxQuote) -> tuple[LineSpec, ...]:
    """The lines the orchestrator builds for a cross-currency transfer. / Orkestratörün kurduğu satırlar."""
    s, d = quote.source_currency, quote.destination_currency
    lines = [
        LineSpec(src, D, quote.source_amount, s),
        LineSpec(fx.fx_position_ref(s), C, quote.source_amount, s),
        LineSpec(fx.fx_position_ref(d), D, quote.mid_destination_amount, d),
        LineSpec(dst, C, quote.destination_amount, d),
    ]
    if quote.revenue > 0:
        lines.append(LineSpec(fx.fx_revenue_ref(d), C, quote.revenue, d))
    return tuple(lines)


def _post(session_factory, lines, currency="USD", reference=None, entry_type=EntryType.TRANSFER):
    spec = EntrySpec(reference=reference or f"PAY-{uuid.uuid4()}", entry_type=entry_type, currency=currency,
                     lines=tuple(lines), payment_id=uuid.uuid4())
    with session_factory.begin() as s:
        return post_entry(s, spec)


@pytest.fixture
def usd_eur(ledger):
    usd, _ = ledger.open_account("USD")
    eur, _ = ledger.open_account("EUR")
    ledger.deposit(usd, "500.00")
    return usd, eur


def test_fx_transfer_balances_per_currency_and_books_revenue(ledger, session_factory, usd_eur):
    usd, eur = usd_eur
    quote = fx.make_quote(RATES, Decimal("100.00"), "USD", "EUR", now=fx_now())
    before_rev = ledger.balance(fx.fx_revenue_ref("EUR"))
    result = _post(session_factory, _fx_transfer_lines(usd, eur, quote))
    assert (ledger.balance(usd), ledger.balance(eur)) == (Decimal("400.00"), Decimal("91.54"))
    assert ledger.balance(fx.fx_revenue_ref("EUR")) - before_rev == Decimal("0.46")
    assert {line.currency for line in result.lines} == {"USD", "EUR"}
    with session_factory() as s:
        stored = s.execute(select(JournalLine.currency, JournalLine.amount)
                           .where(JournalLine.entry_id == result.entry_id).order_by(JournalLine.line_no)).all()
    assert [c for c, _ in stored] == ["USD", "USD", "EUR", "EUR", "EUR"]


def test_fx_entry_must_balance_in_every_currency(session_factory, usd_eur):
    usd, eur = usd_eur
    lines = (LineSpec(usd, D, Decimal("10.00"), "USD"), LineSpec(fx.fx_position_ref("USD"), C, Decimal("10.00"), "USD"),
             LineSpec(fx.fx_position_ref("EUR"), D, Decimal("9.20"), "EUR"), LineSpec(eur, C, Decimal("9.00"), "EUR"))
    with pytest.raises(PostingRejected) as err:
        _post(session_factory, lines)
    assert err.value.code is FailureCode.UNBALANCED_ENTRY and err.value.details["currency"] == "EUR"


def test_line_currency_must_match_its_account(session_factory, usd_eur):
    usd, eur = usd_eur
    lines = (LineSpec(usd, D, Decimal("5.00"), "USD"), LineSpec(eur, C, Decimal("5.00"), "USD"))  # eur is EUR
    with pytest.raises(PostingRejected) as err:
        _post(session_factory, lines)
    assert err.value.code is FailureCode.CURRENCY_MISMATCH


def test_database_trigger_rejects_line_in_foreign_currency(session_factory, usd_eur):
    """Second line of defence: the deferred trigger checks each line against its account's currency."""
    usd, _ = usd_eur
    lines = (LineSpec(usd, D, Decimal("1.00")), LineSpec("SYSTEM:CASH:USD", C, Decimal("1.00")))
    result = _post(session_factory, lines, entry_type=EntryType.WITHDRAWAL)
    with pytest.raises(Exception, match=r"differs from its account"), session_factory.begin() as s:
            s.execute(text("INSERT INTO journal_lines (entry_id, ledger_account_id, direction, amount, currency, "
                           "line_no, balance_after) SELECT :e, ledger_account_id, 'DEBIT', 1, 'EUR', 99, 0 "
                           "FROM journal_lines WHERE entry_id = :e LIMIT 1"), {"e": result.entry_id})


def test_fx_reversal_restores_both_currencies(ledger, session_factory, usd_eur):
    usd, eur = usd_eur
    quote = fx.make_quote(RATES, Decimal("50.00"), "USD", "EUR", now=fx_now())
    pid = uuid.uuid4()
    spec = EntrySpec(reference=f"PAY-{pid}", entry_type=EntryType.TRANSFER, currency="USD",
                     lines=_fx_transfer_lines(usd, eur, quote), payment_id=pid)
    with session_factory.begin() as s:
        original = post_entry(s, spec)
    with session_factory.begin() as s:
        rev = post_reversal(s, reference=f"REV-{pid}", original_reference=original.reference, payment_id=pid)
    assert (ledger.balance(usd), ledger.balance(eur)) == (Decimal("500.00"), Decimal("0"))
    assert sorted(line.currency for line in rev.lines) == ["EUR", "EUR", "EUR", "USD", "USD"]


def test_revaluation_books_exactly_the_change_in_net_position(ledger, session_factory, usd_eur):
    usd, eur = usd_eur
    with session_factory.begin() as s:  # align the books with the current rates first (shared test database)
        fx_revaluation.revalue(s, RATES, triggered_by="test")
    _post(session_factory, _fx_transfer_lines(usd, eur, fx.make_quote(RATES, Decimal("200.00"), "USD", "EUR",
                                                                      now=fx_now())))
    with session_factory.begin() as s:
        same = fx_revaluation.revalue(s, RATES, triggered_by="test")
    assert same.delta == 0 and same.entry_id is None  # a trade at mid rates nets to zero in USD

    moved = {**RATES, "EUR": Decimal("0.80000000")}  # EUR strengthens → the bank's EUR long gains
    with session_factory() as s:
        balances = {c: Decimal(p["balance"]) for c, p in fx_revaluation.positions(s, RATES).items()}
    expected = (sum(fx.base_value(b, c, moved) for c, b in balances.items())
                - sum(fx.base_value(b, c, RATES) for c, b in balances.items()))
    pnl_before = ledger.balance(fx.FX_PNL_REF)
    with session_factory.begin() as s:
        run = fx_revaluation.revalue(s, moved, triggered_by="test")
    assert run.delta == expected and run.entry_id is not None
    assert ledger.balance(fx.FX_PNL_REF) - pnl_before == expected
    assert ledger.balance(fx.FX_REVALUATION_REF) == run.net_position_base
    with session_factory.begin() as s:
        again = fx_revaluation.revalue(s, moved, triggered_by="test")
    assert again.delta == 0
    with session_factory() as s:
        assert s.get(FxRevaluationRun, run.id).positions["EUR"]["balance"] == balances_str(balances["EUR"])


def test_revaluation_runs_are_append_only(session_factory):
    with session_factory.begin() as s:
        run = fx_revaluation.revalue(s, RATES, triggered_by="test")
    with pytest.raises(Exception, match="append-only"), session_factory.begin() as s:
            s.execute(text("DELETE FROM fx_revaluation_runs WHERE id = :i"), {"i": run.id})


def fx_now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def balances_str(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01')):f}"
