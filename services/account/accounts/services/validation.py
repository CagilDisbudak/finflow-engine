"""Payment account validation (saga step ``VALIDATE_ACCOUNTS``).

Ödeme hesap doğrulaması (saga adımı ``VALIDATE_ACCOUNTS``).

Rules / Kurallar:

* TRANSFER, WALLET_TRANSFER, REFUND need a source and a destination (different accounts → else
  ``SAME_ACCOUNT``); WITHDRAWAL needs only the source; DEPOSIT validates only the destination.
  Havale/cüzdan/iade iki hesap ister; para çekme yalnızca kaynak; para yatırma yalnızca hedef hesabı doğrular.
* Ownership (initiator must own the source → else ``NOT_OWNER``) for TRANSFER, WALLET_TRANSFER, WITHDRAWAL and
  REFUND. Deposits may be made by staff into any account, so no ownership check.
  Sahiplik kontrolü (başlatan kişi kaynak hesabın sahibi olmalı).
* WALLET_TRANSFER requires both accounts to be wallets (``WALLET_REQUIRED``).
* Every involved account must be ACTIVE (``ACCOUNT_NOT_ACTIVE``) and in the payment currency
  (``CURRENCY_MISMATCH``). Missing accounts → ``ACCOUNT_NOT_FOUND``.

Validation has no side effects, so a re-sent command is simply evaluated again; the orchestrator accepts only
the first reply for a step. / Doğrulamanın yan etkisi yoktur; yeniden gönderilen komut tekrar değerlendirilir.
"""

from __future__ import annotations

import uuid

from finflow_common.events.schemas import (
    AccountSnapshot,
    AccountsValidated,
    AccountValidationFailed,
    PaymentType,
    ValidatePaymentCommand,
)

from accounts.models import Account
from accounts.services.common import Reply

ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
NOT_OWNER = "NOT_OWNER"
ACCOUNT_NOT_ACTIVE = "ACCOUNT_NOT_ACTIVE"
CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
SAME_ACCOUNT = "SAME_ACCOUNT"
WALLET_REQUIRED = "WALLET_REQUIRED"

TWO_ACCOUNT_TYPES = frozenset({PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.REFUND})
OWNERSHIP_TYPES = frozenset(
    {PaymentType.TRANSFER, PaymentType.WALLET_TRANSFER, PaymentType.WITHDRAWAL, PaymentType.REFUND}
)


class _Rejected(Exception):
    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


def _snapshot(account: Account | None) -> AccountSnapshot | None:
    if account is None:
        return None
    return AccountSnapshot(account_id=account.id, customer_id=account.customer_id, currency=account.currency,
                           status=account.status, account_type=account.account_type)


def _load(account_id: uuid.UUID | None, role: str) -> Account:
    if account_id is None:
        raise _Rejected(ACCOUNT_NOT_FOUND, f"A {role} account is required for this payment type")
    account = Account.objects.filter(pk=account_id).first()
    if account is None:
        raise _Rejected(ACCOUNT_NOT_FOUND, f"The {role} account does not exist")
    return account


def _check(cmd: ValidatePaymentCommand) -> tuple[Account | None, Account | None]:
    needs_source = cmd.payment_type != PaymentType.DEPOSIT
    needs_destination = cmd.payment_type in TWO_ACCOUNT_TYPES or cmd.payment_type == PaymentType.DEPOSIT

    if (needs_source and needs_destination and cmd.source_account_id is not None
            and cmd.source_account_id == cmd.destination_account_id):
        raise _Rejected(SAME_ACCOUNT, "Source and destination accounts must differ")
    source = _load(cmd.source_account_id, "source") if needs_source else None
    destination = _load(cmd.destination_account_id, "destination") if needs_destination else None

    if cmd.payment_type in OWNERSHIP_TYPES and source is not None and source.customer_id != cmd.initiator_id:
        raise _Rejected(NOT_OWNER, "The initiator does not own the source account")
    if cmd.payment_type == PaymentType.WALLET_TRANSFER and any(
        a.account_type != Account.Type.WALLET for a in (source, destination) if a is not None
    ):
        raise _Rejected(WALLET_REQUIRED, "Wallet transfers require wallet accounts on both sides")
    for role, account in (("source", source), ("destination", destination)):
        if account is not None and account.status != Account.Status.ACTIVE:
            raise _Rejected(ACCOUNT_NOT_ACTIVE, f"The {role} account is {account.status}")
    # Cross-currency transfers name the destination currency explicitly. / Dövizli transfer hedef parayı belirtir.
    expected = {"source": cmd.currency, "destination": cmd.destination_currency or cmd.currency}
    for role, account in (("source", source), ("destination", destination)):
        if account is not None and account.currency != expected[role]:
            raise _Rejected(CURRENCY_MISMATCH,
                            f"The {role} account currency is {account.currency}, expected {expected[role]}")
    return source, destination


def validate_payment(cmd: ValidatePaymentCommand) -> Reply:
    """Validate the accounts of a payment. / Bir ödemenin hesaplarını doğrular."""
    saga = {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step}
    try:
        source, destination = _check(cmd)
    except _Rejected as rejected:
        return Reply("account.validation_failed",
                     AccountValidationFailed(**saga, reason_code=rejected.code, reason=rejected.reason))
    return Reply("account.validated",
                 AccountsValidated(**saga, source=_snapshot(source), destination=_snapshot(destination)))
