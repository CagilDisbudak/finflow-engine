"""Test helpers: account factory, command builders, outbox readers, fake chaos.

Test yardımcıları: hesap fabrikası, komut oluşturucular, outbox okuyucuları, sahte chaos.
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from finflow_common.chaos import Chaos
from finflow_common.events import new_event
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import (
    CaptureFundsCommand,
    CreditFundsCommand,
    PaymentType,
    ReleaseFundsCommand,
    ReserveFundsCommand,
    SagaStep,
    ValidatePaymentCommand,
)
from finflow_common.outbox.django_app.models import OutboxMessage
from pydantic import BaseModel

from accounts.account_numbers import generate_account_number
from accounts.models import Account

ORCHESTRATOR = "orchestrator-service"


def create_account(
    customer_id: uuid.UUID | None = None,
    *,
    currency: str = "USD",
    available: str | Decimal = "0",
    reserved: str | Decimal = "0",
    overdraft: str | Decimal = "0",
    account_type: str = "CHECKING",
    status: str = "ACTIVE",
    nickname: str = "",
) -> Account:
    return Account.objects.create(
        customer_id=customer_id or uuid.uuid4(),
        account_number=generate_account_number(),
        account_type=account_type,
        currency=currency,
        available_balance=Decimal(available),
        reserved_balance=Decimal(reserved),
        overdraft_limit=Decimal(overdraft),
        status=status,
        nickname=nickname,
    )


def envelope(event_type: str, payload: BaseModel, *, event_id: uuid.UUID | None = None,
             correlation_id: str = "corr-test-0001") -> EventEnvelope:
    """A command envelope as the orchestrator would publish it. / Orkestratörün yayımlayacağı komut zarfı."""
    return new_event(event_type, payload, producer=ORCHESTRATOR, key=str(payload.payment_id),  # type: ignore[attr-defined]
                     correlation_id=correlation_id, event_id=event_id)


def reserve_cmd(account: Account | uuid.UUID, amount: str = "100.00", *, operation_id: str | None = None,
                payment_id: uuid.UUID | None = None, currency: str = "USD", **extra: Any) -> ReserveFundsCommand:
    payment_id = payment_id or uuid.uuid4()
    account_id = account.id if isinstance(account, Account) else account
    return ReserveFundsCommand(saga_id=uuid.uuid4(), payment_id=payment_id, step=SagaStep.RESERVE_FUNDS,
                               operation_id=operation_id or str(payment_id), account_id=account_id,
                               amount=amount, currency=currency, **extra)


def release_cmd(operation_id: str, payment_id: uuid.UUID | None = None) -> ReleaseFundsCommand:
    return ReleaseFundsCommand(saga_id=uuid.uuid4(), payment_id=payment_id or uuid.uuid4(),
                               step=SagaStep.RELEASE_FUNDS, operation_id=operation_id, reason="compensation")


def capture_cmd(operation_id: str, destination: Account | uuid.UUID | None = None,
                payment_id: uuid.UUID | None = None) -> CaptureFundsCommand:
    dest_id = destination.id if isinstance(destination, Account) else destination
    return CaptureFundsCommand(saga_id=uuid.uuid4(), payment_id=payment_id or uuid.uuid4(),
                               step=SagaStep.CAPTURE_FUNDS, operation_id=operation_id,
                               destination_account_id=dest_id)


def credit_cmd(account: Account | uuid.UUID, amount: str = "50.00", *, operation_id: str | None = None,
               currency: str = "USD") -> CreditFundsCommand:
    payment_id = uuid.uuid4()
    account_id = account.id if isinstance(account, Account) else account
    return CreditFundsCommand(saga_id=uuid.uuid4(), payment_id=payment_id, step=SagaStep.CREDIT_FUNDS,
                              operation_id=operation_id or str(payment_id), account_id=account_id,
                              amount=amount, currency=currency)


def validate_cmd(payment_type: PaymentType, initiator: uuid.UUID, *, source: Account | None = None,
                 destination: Account | None = None, amount: str = "10.00",
                 currency: str = "USD") -> ValidatePaymentCommand:
    return ValidatePaymentCommand(
        saga_id=uuid.uuid4(), payment_id=uuid.uuid4(), step=SagaStep.VALIDATE_ACCOUNTS, payment_type=payment_type,
        initiator_id=initiator, source_account_id=source.id if source else None,
        destination_account_id=destination.id if destination else None, amount=amount, currency=currency,
    )


def outbox_envelopes(event_type: str | None = None) -> list[EventEnvelope]:
    rows = OutboxMessage.objects.order_by("id")
    if event_type is not None:
        rows = rows.filter(event_type=event_type)
    return [EventEnvelope.model_validate(row.payload) for row in rows]


class FakeRedis:
    """Minimal stand-in for the Redis client used by ``Chaos``. / ``Chaos`` için sahte Redis."""

    def __init__(self, values: dict[str, str] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str) -> str | None:
        return self.values.get(key)


def fake_chaos(**faults: str) -> Chaos:
    client = FakeRedis({f"chaos:account:{name}": value for name, value in faults.items()})
    return Chaos("account", client=client, ttl_cache=0)


def refresh(account: Account) -> Account:
    account.refresh_from_db()
    return account
