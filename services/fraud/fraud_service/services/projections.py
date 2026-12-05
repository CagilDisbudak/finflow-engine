"""Behavioural projections built from domain events. / Alan olaylarından oluşturulan davranış projeksiyonları.

Inputs / Girdiler: ``customer.registered``, ``account.created``, ``payment.requested``,
``payment.status_changed``. Callers run these inside the inbox-deduplicated transaction.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from finflow_common.events.schemas import AccountCreated, CustomerRegistered, PaymentLifecycleEvent, PaymentRequested
from fraud_service import repositories as repo


def apply_customer_registered(session: Session, event: CustomerRegistered) -> None:
    repo.upsert_customer(session, event.customer_id, str(event.role), event.registered_at)


def apply_account_created(session: Session, event: AccountCreated) -> None:
    repo.upsert_account(session, account_id=event.account_id, customer_id=event.customer_id,
                        account_type=str(event.account_type), currency=event.currency, opened_at=event.created_at)


def apply_payment_requested(session: Session, event: PaymentRequested) -> None:
    repo.ensure_observation(
        session, payment_id=event.payment_id, payment_type=str(event.payment_type), initiator_id=event.initiator_id,
        source_account_id=event.source_account_id, destination_account_id=event.destination_account_id,
        amount=event.amount, currency=event.currency, requested_at=event.requested_at,
    )


def apply_payment_status_changed(session: Session, event: PaymentLifecycleEvent) -> None:
    """Tolerates arrival before ``payment.requested`` (no cross-topic ordering). / Sırasız gelişe dayanıklı."""
    repo.ensure_observation(
        session, payment_id=event.payment_id, payment_type=str(event.payment_type), initiator_id=event.initiator_id,
        source_account_id=event.source_account_id, destination_account_id=event.destination_account_id,
        amount=event.amount, currency=event.currency, requested_at=event.created_at or event.changed_at,
    )
    repo.apply_status(session, event.payment_id, str(event.to_status), event.changed_at)
