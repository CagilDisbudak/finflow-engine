"""Cross-currency TRANSFER saga: FX facts flow into every command. / Dövizli transfer sagası."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from finflow_common.events.schemas import PaymentType, SagaStatus

from tests.support.builders import Parties, fire, start, start_reversal

FX = {"amount": "100.00", "currency": "USD", "destination_amount": "91.54", "destination_currency": "EUR",
      "fx_rate": "0.91540000", "fx_mid_rate": "0.92000000"}


def _balanced(lines, entry_currency):
    totals = defaultdict(Decimal)
    for line in lines:
        sign = 1 if line["direction"] == "DEBIT" else -1
        totals[line.get("currency", entry_currency)] += sign * Decimal(line["amount"])
    return all(v == 0 for v in totals.values()), set(totals)


def test_fx_transfer_commands():
    p = Parties()
    d0 = start(PaymentType.TRANSFER, p, **FX)
    validate = d0.emitted("account.validate_payment")[0]
    assert (validate["currency"], validate["destination_currency"]) == ("USD", "EUR")
    d1 = fire(d0.new_state, "account.validated", owners=p)
    d2 = fire(d1.new_state, "fraud.checked")
    reserve = d2.emitted("account.reserve_funds")[0]
    assert (reserve["amount"], reserve["currency"], reserve["account_id"]) == ("100.00", "USD", str(p.source))

    d3 = fire(d2.new_state, "funds.reserved")
    post = d3.emitted("ledger.post_entry")[0]
    assert post["currency"] == "USD"
    assert post["lines"] == [
        {"account_ref": str(p.source), "direction": "DEBIT", "amount": "100.00", "currency": "USD"},
        {"account_ref": "SYSTEM:FX:USD", "direction": "CREDIT", "amount": "100.00", "currency": "USD"},
        {"account_ref": "SYSTEM:FX:EUR", "direction": "DEBIT", "amount": "92.00", "currency": "EUR"},
        {"account_ref": str(p.destination), "direction": "CREDIT", "amount": "91.54", "currency": "EUR"},
        {"account_ref": "SYSTEM:FX_REVENUE:EUR", "direction": "CREDIT", "amount": "0.46", "currency": "EUR"},
    ]
    assert _balanced(post["lines"], "USD") == (True, {"USD", "EUR"})

    d4 = fire(d3.new_state, "ledger.posted")
    capture = d4.emitted("account.capture_funds")[0]
    assert (capture["destination_amount"], capture["destination_currency"]) == ("91.54", "EUR")

    d5 = fire(d4.new_state, "funds.captured")
    assert d5.new_state.status == SagaStatus.COMPLETED
    notes = {n["template"]: n["params"] for n in d5.emitted("notification.requested")}
    assert (notes["PAYMENT_COMPLETED"]["amount"], notes["PAYMENT_COMPLETED"]["currency"]) == ("100.00", "USD")
    assert (notes["PAYMENT_RECEIVED"]["amount"], notes["PAYMENT_RECEIVED"]["currency"]) == ("91.54", "EUR")


def test_single_currency_transfer_keeps_the_old_wire_format():
    p = Parties()
    d0 = start(PaymentType.TRANSFER, p)
    assert d0.emitted("account.validate_payment")[0]["destination_currency"] is None
    d3 = fire(fire(fire(d0.new_state, "account.validated", owners=p).new_state, "fraud.checked").new_state,
              "funds.reserved")
    assert all("currency" not in line for line in d3.emitted("ledger.post_entry")[0]["lines"])
    capture = fire(d3.new_state, "ledger.posted").emitted("account.capture_funds")[0]
    assert capture["destination_amount"] is None and capture["destination_currency"] is None


def test_fx_reversal_takes_back_the_destination_amount_and_returns_the_source_amount():
    p = Parties()
    d0 = start_reversal(PaymentType.TRANSFER, p, dst_owner=p.payee, amount="100.00", currency="USD",
                        destination_amount="91.54", destination_currency="EUR")
    reserve = d0.emitted("account.reserve_funds")[0]
    assert (reserve["account_id"], reserve["amount"], reserve["currency"]) == (str(p.destination), "91.54", "EUR")
    d1 = fire(d0.new_state, "funds.reserved")
    d2 = fire(d1.new_state, "ledger.posted")
    capture = d2.emitted("account.capture_funds")[0]
    assert capture["destination_account_id"] == str(p.source)
    assert (capture["destination_amount"], capture["destination_currency"]) == ("100.00", "USD")
