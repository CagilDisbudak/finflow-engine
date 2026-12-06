"""Cross-currency facts in the read model. / Okuma modelinde dövizli kayıtlar."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from projections.models import LedgerLineFact, PaymentFact
from tests.factories import T0, _env, deliver, ledger_posted

pytestmark = pytest.mark.django_db


def test_fx_ledger_lines_keep_their_own_currency():
    pid = uuid.uuid4()
    deliver(ledger_posted(pid, [
        {"account_ref": str(uuid.uuid4()), "direction": "DEBIT", "amount": "100.00", "currency": "USD"},
        {"account_ref": "SYSTEM:FX:USD", "direction": "CREDIT", "amount": "100.00", "currency": "USD"},
        {"account_ref": "SYSTEM:FX:EUR", "direction": "DEBIT", "amount": "92.00", "currency": "EUR"},
        {"account_ref": str(uuid.uuid4()), "direction": "CREDIT", "amount": "91.54", "currency": "EUR"},
        {"account_ref": "SYSTEM:FX_REVENUE:EUR", "direction": "CREDIT", "amount": "0.46", "currency": "EUR"},
    ]))
    rows = list(LedgerLineFact.objects.filter(payment_id=pid).order_by("line_no").values_list("currency", flat=True))
    assert rows == ["USD", "USD", "EUR", "EUR", "EUR"]


def test_payment_fact_records_destination_amount():
    pid = uuid.uuid4()
    deliver(_env("payment.requested", {
        "payment_id": pid, "payment_type": "TRANSFER", "initiator_id": uuid.uuid4(),
        "source_account_id": uuid.uuid4(), "destination_account_id": uuid.uuid4(), "amount": "100.00",
        "currency": "USD", "requested_at": T0, "destination_amount": "91.54", "destination_currency": "EUR",
        "fx_rate": "0.91540000", "fx_mid_rate": "0.92000000",
    }, key=str(pid), producer="payment-service"))
    fact = PaymentFact.objects.get(pk=pid)
    assert (fact.amount, fact.currency) == (Decimal("100.00"), "USD")
    assert (fact.destination_amount, fact.destination_currency) == (Decimal("91.54"), "EUR")
