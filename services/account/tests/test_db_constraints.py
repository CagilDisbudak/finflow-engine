"""Database-level invariants: CHECK constraints, unique keys, append-only trigger (real PostgreSQL).

Veritabanı düzeyi değişmezler: CHECK kısıtları, benzersiz anahtarlar, append-only tetikleyici.
"""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from account_helpers import create_account
from django.db import DatabaseError, IntegrityError, connection, transaction
from django.utils import timezone

from accounts.models import Account, BalanceMovement, FundsReservation

pytestmark = pytest.mark.django_db


def _movement(account: Account, operation_id: str = "op-1", movement_type: str = "CREDIT") -> BalanceMovement:
    return BalanceMovement.objects.create(
        account=account, payment_id=uuid.uuid4(), operation_id=operation_id, movement_type=movement_type,
        available_delta=Decimal("10"), reserved_delta=Decimal("0"),
        available_after=Decimal("10"), reserved_after=Decimal("0"),
    )


def test_available_balance_cannot_drop_below_overdraft_limit() -> None:
    account = create_account(available="0", overdraft="100")
    Account.objects.filter(pk=account.pk).update(available_balance=Decimal("-100"))  # exactly at the limit: OK
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(pk=account.pk).update(available_balance=Decimal("-100.01"))


def test_available_balance_cannot_be_negative_without_overdraft() -> None:
    account = create_account(available="5")
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(pk=account.pk).update(available_balance=Decimal("-0.01"))


@pytest.mark.parametrize(
    "field,value",
    [("reserved_balance", Decimal("-0.01")), ("overdraft_limit", Decimal("-1")), ("status", "DORMANT"),
     ("currency", "JPY"), ("account_type", "LOAN")],
)
def test_account_check_constraints(field: str, value: object) -> None:
    account = create_account()
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.filter(pk=account.pk).update(**{field: value})


def test_account_number_is_unique() -> None:
    account = create_account()
    with pytest.raises(IntegrityError), transaction.atomic():
        Account.objects.create(customer_id=uuid.uuid4(), account_number=account.account_number,
                               account_type="CHECKING", currency="USD")


def test_reservation_amount_must_be_positive_and_operation_unique() -> None:
    account = create_account(available="100")
    expires = timezone.now() + timedelta(minutes=15)
    with pytest.raises(IntegrityError), transaction.atomic():
        FundsReservation.objects.create(operation_id="op-zero", payment_id=uuid.uuid4(), account=account,
                                        amount=Decimal("0"), currency="USD", expires_at=expires)
    FundsReservation.objects.create(operation_id="op-1", payment_id=uuid.uuid4(), account=account,
                                    amount=Decimal("1"), currency="USD", expires_at=expires)
    with pytest.raises(IntegrityError), transaction.atomic():
        FundsReservation.objects.create(operation_id="op-1", payment_id=uuid.uuid4(), account=account,
                                        amount=Decimal("2"), currency="USD", expires_at=expires)


def test_one_movement_per_type_and_operation() -> None:
    account = create_account()
    _movement(account, "op-credit", "CREDIT")
    _movement(account, "op-credit", "RESERVE")  # different type → allowed
    with pytest.raises(IntegrityError), transaction.atomic():
        _movement(account, "op-credit", "CREDIT")


def test_trigger_forbids_update_of_balance_movements() -> None:
    movement = _movement(create_account())
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("UPDATE balance_movements SET available_delta = 0 WHERE id = %s", [movement.id])
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        BalanceMovement.objects.filter(pk=movement.pk).update(available_delta=Decimal("999"))


def test_trigger_forbids_delete_of_balance_movements() -> None:
    movement = _movement(create_account())
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic(), connection.cursor() as cursor:
        cursor.execute("DELETE FROM balance_movements WHERE id = %s", [movement.id])
    with pytest.raises(DatabaseError, match="append-only"), transaction.atomic():
        BalanceMovement.objects.filter(pk=movement.pk).delete()
    assert BalanceMovement.objects.filter(pk=movement.pk).exists()


def test_model_level_guard_rejects_save_and_delete_of_existing_movement() -> None:
    movement = _movement(create_account())
    movement.available_delta = Decimal("1")
    with pytest.raises(ValueError, match="append-only"):
        movement.save()
    with pytest.raises(ValueError, match="append-only"):
        movement.delete()
