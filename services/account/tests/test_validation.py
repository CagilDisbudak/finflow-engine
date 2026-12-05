"""Payment validation rules (``account.validate_payment``). / Ödeme doğrulama kuralları."""

from __future__ import annotations

import uuid

import pytest
from account_helpers import create_account, validate_cmd
from finflow_common.events.schemas import PaymentType

from accounts.services.validation import validate_payment

pytestmark = pytest.mark.django_db

OWNER = uuid.uuid4()


def code(reply) -> str | None:  # noqa: ANN001
    return getattr(reply.payload, "reason_code", None)


def test_valid_transfer_returns_snapshots_of_both_accounts() -> None:
    source, dest = create_account(OWNER), create_account()
    cmd = validate_cmd(PaymentType.TRANSFER, OWNER, source=source, destination=dest)
    reply = validate_payment(cmd)
    assert reply.event_type == "account.validated"
    assert reply.payload.source.account_id == source.id and reply.payload.source.customer_id == OWNER
    assert reply.payload.destination.account_id == dest.id
    assert reply.payload.destination.account_type == "CHECKING" and reply.payload.destination.status == "ACTIVE"
    assert (reply.payload.saga_id, reply.payload.payment_id, reply.payload.step) == (cmd.saga_id, cmd.payment_id,
                                                                                    cmd.step)


@pytest.mark.parametrize("payment_type", [PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND,
                                          PaymentType.WITHDRAWAL])
def test_initiator_must_own_the_source(payment_type: PaymentType) -> None:
    source = create_account(account_type="WALLET")
    dest = create_account(account_type="WALLET")
    reply = validate_payment(validate_cmd(payment_type, OWNER, source=source, destination=dest))
    assert reply.event_type == "account.validation_failed" and code(reply) == "NOT_OWNER"


def test_withdrawal_validates_only_the_source() -> None:
    source = create_account(OWNER)
    other = create_account(status="CLOSED", currency="EUR")
    reply = validate_payment(validate_cmd(PaymentType.WITHDRAWAL, OWNER, source=source, destination=other))
    assert reply.event_type == "account.validated"
    assert reply.payload.destination is None and reply.payload.source.account_id == source.id


def test_deposit_validates_only_destination_without_ownership() -> None:
    dest = create_account()  # owned by someone else: staff may deposit into any account
    reply = validate_payment(validate_cmd(PaymentType.DEPOSIT, OWNER, destination=dest))
    assert reply.event_type == "account.validated"
    assert reply.payload.source is None and reply.payload.destination.account_id == dest.id


@pytest.mark.parametrize("setup,expected", [({"status": "FROZEN"}, "ACCOUNT_NOT_ACTIVE"),
                                            ({"currency": "TRY"}, "CURRENCY_MISMATCH")])
def test_deposit_destination_must_be_active_and_in_currency(setup: dict, expected: str) -> None:
    dest = create_account(**setup)
    assert code(validate_payment(validate_cmd(PaymentType.DEPOSIT, OWNER, destination=dest))) == expected


def test_deposit_without_destination() -> None:
    assert code(validate_payment(validate_cmd(PaymentType.DEPOSIT, OWNER))) == "ACCOUNT_NOT_FOUND"


def test_same_account_is_rejected() -> None:
    account = create_account(OWNER)
    reply = validate_payment(validate_cmd(PaymentType.TRANSFER, OWNER, source=account, destination=account))
    assert code(reply) == "SAME_ACCOUNT"


def test_missing_and_unknown_accounts() -> None:
    source = create_account(OWNER)
    assert code(validate_payment(validate_cmd(PaymentType.TRANSFER, OWNER, source=source))) == "ACCOUNT_NOT_FOUND"
    assert code(validate_payment(validate_cmd(PaymentType.WITHDRAWAL, OWNER))) == "ACCOUNT_NOT_FOUND"
    ghost = create_account()
    cmd = validate_cmd(PaymentType.TRANSFER, OWNER, source=source, destination=ghost)
    ghost.delete()
    assert code(validate_payment(cmd)) == "ACCOUNT_NOT_FOUND"


def test_wallet_transfer_requires_wallets_on_both_sides() -> None:
    wallet, checking = create_account(OWNER, account_type="WALLET"), create_account(account_type="CHECKING")
    reply = validate_payment(validate_cmd(PaymentType.WALLET_TRANSFER, OWNER, source=wallet, destination=checking))
    assert code(reply) == "WALLET_REQUIRED"
    other_wallet = create_account(account_type="WALLET")
    reply = validate_payment(validate_cmd(PaymentType.WALLET_TRANSFER, OWNER, source=wallet,
                                          destination=other_wallet))
    assert reply.event_type == "account.validated"


@pytest.mark.parametrize("side", ["source", "destination"])
@pytest.mark.parametrize("status", ["FROZEN", "CLOSED"])
def test_both_accounts_must_be_active(side: str, status: str) -> None:
    source = create_account(OWNER, status=status if side == "source" else "ACTIVE")
    dest = create_account(status=status if side == "destination" else "ACTIVE")
    reply = validate_payment(validate_cmd(PaymentType.TRANSFER, OWNER, source=source, destination=dest))
    assert code(reply) == "ACCOUNT_NOT_ACTIVE"
    assert side in reply.payload.reason


@pytest.mark.parametrize("side", ["source", "destination"])
def test_currency_must_match_on_both_sides(side: str) -> None:
    source = create_account(OWNER, currency="EUR" if side == "source" else "USD")
    dest = create_account(currency="EUR" if side == "destination" else "USD")
    reply = validate_payment(validate_cmd(PaymentType.TRANSFER, OWNER, source=source, destination=dest))
    assert code(reply) == "CURRENCY_MISMATCH"


def test_refund_source_is_owned_by_the_recipient_initiator() -> None:
    recipient_account = create_account(OWNER)
    original_payer = create_account()
    reply = validate_payment(validate_cmd(PaymentType.REFUND, OWNER, source=recipient_account,
                                          destination=original_payer))
    assert reply.event_type == "account.validated"
