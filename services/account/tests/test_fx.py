"""Cross-currency transfers in the account service: validation and capture. / Dövizli transferler."""

from __future__ import annotations

import uuid
from decimal import Decimal as D

import pytest
from account_helpers import create_account, reserve_cmd, validate_cmd
from finflow_common.events.schemas import CaptureFundsCommand, PaymentType, SagaStep

from accounts.models import BalanceMovement
from accounts.services import funds
from accounts.services.validation import validate_payment

pytestmark = pytest.mark.django_db


def fx_capture(operation_id, destination, amount="91.54", currency="EUR"):
    return CaptureFundsCommand(saga_id=uuid.uuid4(), payment_id=uuid.uuid4(), step=SagaStep.CAPTURE_FUNDS,
                               operation_id=operation_id, destination_account_id=destination.id,
                               destination_amount=amount, destination_currency=currency)


def test_validation_accepts_destination_in_the_named_currency():
    owner = uuid.uuid4()
    src, dst = create_account(owner, currency="USD"), create_account(currency="EUR")
    cmd = validate_cmd(PaymentType.TRANSFER, owner, source=src, destination=dst, currency="USD")
    assert validate_payment(cmd).payload.reason_code == "CURRENCY_MISMATCH"  # without destination_currency
    fx_cmd = cmd.model_copy(update={"destination_currency": "EUR"})
    assert validate_payment(fx_cmd).event_type == "account.validated"
    wrong = cmd.model_copy(update={"destination_currency": "GBP"})
    assert validate_payment(wrong).payload.reason_code == "CURRENCY_MISMATCH"


def test_capture_debits_source_currency_and_credits_converted_amount():
    src, dst = create_account(available="500"), create_account(currency="EUR", available="10")
    funds.reserve_funds(reserve_cmd(src, "100.00", operation_id="op-fx"))
    reply = funds.capture_funds(fx_capture("op-fx", dst))
    assert reply.event_type == "funds.captured"
    assert (reply.payload.amount, reply.payload.currency) == (D("100.00"), "USD")
    assert (reply.payload.destination_amount, reply.payload.destination_currency) == (D("91.54"), "EUR")
    src.refresh_from_db()
    dst.refresh_from_db()
    assert (src.available_balance, src.reserved_balance) == (D("400"), D("0"))
    assert dst.available_balance == D("101.54")
    credit = BalanceMovement.objects.get(operation_id="op-fx", movement_type="CAPTURE_CREDIT")
    assert credit.available_delta == D("91.54")
    again = funds.capture_funds(fx_capture("op-fx", dst))  # redelivery moves nothing
    dst.refresh_from_db()
    assert again.event_type == "funds.captured" and dst.available_balance == D("101.54")


def test_capture_rejects_wrong_or_incomplete_fx_details():
    src, dst = create_account(available="500"), create_account(currency="EUR")
    funds.reserve_funds(reserve_cmd(src, "100.00", operation_id="op-a"))
    assert funds.capture_funds(fx_capture("op-a", dst, currency="GBP")).payload.reason_code == "CURRENCY_MISMATCH"
    src2 = create_account(available="500")
    funds.reserve_funds(reserve_cmd(src2, "100.00", operation_id="op-b"))
    half = CaptureFundsCommand(saga_id=uuid.uuid4(), payment_id=uuid.uuid4(), step=SagaStep.CAPTURE_FUNDS,
                               operation_id="op-b", destination_account_id=dst.id, destination_amount="5.00")
    assert funds.capture_funds(half).payload.reason_code == "CURRENCY_MISMATCH"


def test_fx_reversal_returns_the_source_amount():
    """Reversal: reserve the EUR amount on the former destination, credit the USD amount back to the source."""
    usd, eur = create_account(available="0"), create_account(currency="EUR", available="91.54")
    funds.reserve_funds(reserve_cmd(eur, "91.54", currency="EUR", operation_id="op-rev"))
    reply = funds.capture_funds(fx_capture("op-rev", usd, amount="100.00", currency="USD"))
    usd.refresh_from_db()
    eur.refresh_from_db()
    assert reply.event_type == "funds.captured"
    assert (usd.available_balance, eur.available_balance, eur.reserved_balance) == (D("100.00"), D("0"), D("0"))
