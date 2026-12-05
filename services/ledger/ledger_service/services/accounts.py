"""Ledger account lifecycle (opened from ``account.created``). / Defter hesabı yaşam döngüsü.

A customer bank account or wallet is a **liability** of the bank towards the customer, so its ledger
account is ``LIABILITY`` / ``CREDIT``-normal. Overdraft-enabled accounts may go negative.
Müşteri hesabı bankanın müşteriye olan **yükümlülüğüdür**; bu nedenle defter hesabı ``LIABILITY`` ve
``CREDIT`` yönlüdür. Kredili mevduat (overdraft) tanımlı hesaplar negatife düşebilir.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from finflow_common.events.schemas import AccountCreated, Direction, system_cash_ref
from finflow_common.logging import get_logger
from sqlalchemy.orm import Session

from ledger_service.domain.posting import AccountClass
from ledger_service.repositories import LedgerRepository

log = get_logger(__name__)


def open_customer_account(
    session: Session,
    *,
    account_id: uuid.UUID,
    customer_id: uuid.UUID,
    currency: str,
    overdraft_limit: Decimal = Decimal("0"),
) -> bool:
    """Open the ledger account of a customer account; idempotent by ``account_ref``.

    Müşteri hesabının defter hesabını açar; ``account_ref`` ile idempotenttir. ``True`` → yeni açıldı.
    """
    created = LedgerRepository(session).create_account_if_absent(
        account_ref=str(account_id),
        customer_id=customer_id,
        account_class=AccountClass.LIABILITY.value,
        normal_side=Direction.CREDIT.value,
        currency=currency,
        allow_negative=overdraft_limit > 0,
        balance=Decimal("0"),
        version=0,
    )
    log.info("ledger_account_opened" if created else "ledger_account_exists", account_ref=str(account_id))
    return created


def open_from_event(session: Session, event: AccountCreated) -> bool:
    return open_customer_account(
        session,
        account_id=event.account_id,
        customer_id=event.customer_id,
        currency=event.currency,
        overdraft_limit=event.overdraft_limit,
    )


def ensure_system_cash_account(session: Session, currency: str) -> bool:
    """Create ``SYSTEM:CASH:<CUR>`` if missing (the migration seeds the supported currencies).

    ``SYSTEM:CASH:<CUR>`` hesabını yoksa oluşturur (migration desteklenen para birimlerini zaten ekler).
    """
    return LedgerRepository(session).create_account_if_absent(
        account_ref=system_cash_ref(currency),
        customer_id=None,
        account_class=AccountClass.ASSET.value,
        normal_side=Direction.DEBIT.value,
        currency=currency,
        allow_negative=True,
        balance=Decimal("0"),
        version=0,
    )
