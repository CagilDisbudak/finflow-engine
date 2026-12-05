"""Shared building blocks for account application services: replies, row locks, balance movements.

Hesap uygulama servisleri için ortak yapı taşları: yanıtlar, satır kilitleri, bakiye hareketleri.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from django.db import transaction
from pydantic import BaseModel

from accounts.models import Account, BalanceMovement

SERVICE = "account-service"


@dataclass(frozen=True)
class Reply:
    """Outcome of a saga command: event type + validated payload. / Saga komutu sonucu."""

    event_type: str
    payload: BaseModel

    @property
    def succeeded(self) -> bool:
        return not self.event_type.endswith("_failed")


def lock_account(account_id: uuid.UUID) -> Account | None:
    """``SELECT … FOR UPDATE`` one account (caller must be inside a transaction).

    Tek bir hesabı ``SELECT … FOR UPDATE`` ile kilitler (çağıran bir işlem içinde olmalıdır).
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("row locks require an open transaction / satır kilidi için açık işlem gerekir")
    return Account.objects.select_for_update().filter(pk=account_id).first()


def lock_accounts(account_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, Account]:
    """Lock several accounts **one by one in ascending id order** to rule out deadlocks.

    Birden fazla hesabı kilitlenme (deadlock) olmaması için **artan kimlik sırasıyla tek tek** kilitler.
    Every code path that needs more than one account row uses this function, so two transactions can never
    hold locks in opposite orders.
    """
    locked: dict[uuid.UUID, Account] = {}
    for account_id in sorted(set(account_ids)):
        account = lock_account(account_id)
        if account is not None:
            locked[account_id] = account
    return locked


def apply_movement(
    account: Account,
    *,
    movement_type: BalanceMovement.Type,
    available_delta: Decimal,
    reserved_delta: Decimal,
    operation_id: str,
    payment_id: uuid.UUID | None,
) -> BalanceMovement:
    """Change balances of a **locked** account and append the matching balance movement.

    **Kilitli** bir hesabın bakiyelerini değiştirir ve ilgili bakiye hareketini ekler. The CHECK constraints
    (``available >= -overdraft``, ``reserved >= 0``) are the last line of defence if a caller ever skips a
    business check. / Bir çağıran iş kuralını atlarsa CHECK kısıtları son savunma hattıdır.
    """
    account.available_balance += available_delta
    account.reserved_balance += reserved_delta
    account.version += 1
    account.save(update_fields=["available_balance", "reserved_balance", "version", "updated_at"])
    return BalanceMovement.objects.create(
        account=account,
        payment_id=payment_id,
        operation_id=operation_id,
        movement_type=movement_type,
        available_delta=available_delta,
        reserved_delta=reserved_delta,
        available_after=account.available_balance,
        reserved_after=account.reserved_balance,
    )
