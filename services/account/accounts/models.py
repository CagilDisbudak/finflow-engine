"""Account database models (ARCHITECTURE §9 "account db").

Hesap veritabanı modelleri (ARCHITECTURE §9).

Money columns are ``NUMERIC(20,4)`` and mapped to ``decimal.Decimal``; floats never touch them.
Financial invariants are enforced by the database itself, not only by application code:
Para sütunları ``NUMERIC(20,4)``'tür; finansal değişmezler uygulama koduyla birlikte veritabanı tarafından da
korunur:

* INV-6 ``available_balance >= -overdraft_limit`` and ``reserved_balance >= 0`` (CHECK constraints).
* INV-7 one reservation per ``operation_id`` (UNIQUE) moving RESERVED → RELEASED | CAPTURED once.
* ``balance_movements`` is append-only (``BEFORE UPDATE OR DELETE`` trigger, migration 0002).
"""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

from django.db import models
from django.db.models import F, Q
from finflow_common.money import SUPPORTED_CURRENCIES

MONEY = {"max_digits": 20, "decimal_places": 4}
ZERO = Decimal("0")
CURRENCIES = sorted(SUPPORTED_CURRENCIES)


class Account(models.Model):
    """Customer account or wallet with operational balances. / Operasyonel bakiyeli müşteri hesabı."""

    class Type(models.TextChoices):
        CHECKING = "CHECKING"
        SAVINGS = "SAVINGS"
        WALLET = "WALLET"

    class Status(models.TextChoices):
        ACTIVE = "ACTIVE"
        FROZEN = "FROZEN"
        CLOSED = "CLOSED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    customer_id = models.UUIDField(db_index=True)
    account_number = models.CharField(max_length=34, unique=True)
    account_type = models.CharField(max_length=16, choices=Type.choices)
    currency = models.CharField(max_length=3)
    available_balance = models.DecimalField(**MONEY, default=ZERO)
    reserved_balance = models.DecimalField(**MONEY, default=ZERO)
    overdraft_limit = models.DecimalField(**MONEY, default=ZERO)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE)
    nickname = models.CharField(max_length=64, blank=True, default="")
    holder_initials = models.CharField(max_length=12, blank=True, default="")
    #: Legal entity of the banking group that keeps the books (ADR-0015). / Defteri tutan grup şirketi.
    tenant = models.CharField(max_length=32, default="finflow", db_index=True)
    version = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "accounts"
        ordering = ["created_at", "id"]
        indexes = [models.Index(fields=["customer_id", "created_at"], name="ix_accounts_customer_created")]
        constraints = [
            # INV-6: never below the overdraft limit / kredili limitin altına asla düşmez
            models.CheckConstraint(condition=Q(available_balance__gte=-F("overdraft_limit")),
                                   name="ck_accounts_available_within_overdraft"),
            models.CheckConstraint(condition=Q(reserved_balance__gte=0), name="ck_accounts_reserved_non_negative"),
            models.CheckConstraint(condition=Q(overdraft_limit__gte=0), name="ck_accounts_overdraft_non_negative"),
            models.CheckConstraint(condition=Q(status__in=["ACTIVE", "FROZEN", "CLOSED"]), name="ck_accounts_status"),
            models.CheckConstraint(condition=Q(account_type__in=["CHECKING", "SAVINGS", "WALLET"]),
                                   name="ck_accounts_type"),
            models.CheckConstraint(condition=Q(currency__in=CURRENCIES), name="ck_accounts_currency"),
        ]

    def __str__(self) -> str:
        return f"Account({self.id}, {self.status})"

    @property
    def total_balance(self) -> Decimal:
        return self.available_balance + self.reserved_balance

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE


class FundsReservation(models.Model):
    """Funds earmarked for one saga operation. / Bir saga işlemi için ayrılmış fon."""

    class Status(models.TextChoices):
        RESERVED = "RESERVED"
        RELEASED = "RELEASED"
        CAPTURED = "CAPTURED"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    operation_id = models.CharField(max_length=128, unique=True)
    payment_id = models.UUIDField(db_index=True)
    saga_id = models.UUIDField(null=True, blank=True)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="reservations")
    amount = models.DecimalField(**MONEY)
    currency = models.CharField(max_length=3)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.RESERVED)
    destination_account = models.ForeignKey(Account, on_delete=models.PROTECT, null=True, blank=True,
                                            related_name="incoming_captures")
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "funds_reservations"
        indexes = [
            models.Index(fields=["expires_at"], name="ix_reservations_open_expiry",
                         condition=Q(status="RESERVED")),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="ck_reservations_amount_positive"),
            models.CheckConstraint(condition=Q(status__in=["RESERVED", "RELEASED", "CAPTURED"]),
                                   name="ck_reservations_status"),
        ]

    def __str__(self) -> str:
        return f"FundsReservation({self.operation_id}, {self.status})"


class BalanceMovement(models.Model):
    """Append-only journal of every operational balance change. / Değiştirilemez bakiye hareketi kaydı."""

    class Type(models.TextChoices):
        RESERVE = "RESERVE"
        RELEASE = "RELEASE"
        CAPTURE_DEBIT = "CAPTURE_DEBIT"
        CAPTURE_CREDIT = "CAPTURE_CREDIT"
        CREDIT = "CREDIT"

    id = models.BigAutoField(primary_key=True)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="movements")
    payment_id = models.UUIDField(null=True, blank=True, db_index=True)
    operation_id = models.CharField(max_length=128)
    movement_type = models.CharField(max_length=16, choices=Type.choices)
    available_delta = models.DecimalField(**MONEY)
    reserved_delta = models.DecimalField(**MONEY)
    available_after = models.DecimalField(**MONEY)
    reserved_after = models.DecimalField(**MONEY)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "balance_movements"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["account", "created_at"], name="ix_movements_account_created")]
        constraints = [
            # One movement of each type per operation: makes credits (and every other step) idempotent by
            # operation_id at the database level. / Her işlem için her türden tek hareket (idempotent alacak).
            models.UniqueConstraint(fields=["operation_id", "movement_type"], name="uq_movements_operation_type"),
            models.CheckConstraint(
                condition=Q(movement_type__in=["RESERVE", "RELEASE", "CAPTURE_DEBIT", "CAPTURE_CREDIT", "CREDIT"]),
                name="ck_movements_type",
            ),
        ]

    def __str__(self) -> str:
        return f"BalanceMovement({self.movement_type}, {self.operation_id})"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ValueError("balance_movements is append-only / bakiye hareketleri değiştirilemez")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        raise ValueError("balance_movements is append-only / bakiye hareketleri silinemez")


class FundsOperationFailure(models.Model):
    """Recorded rejection of a funds command, so re-sent commands re-emit the original outcome.

    Bir fon komutunun reddi kaydedilir; yeniden gönderilen komutlar aynı sonucu yeniden yayımlar.

    Re-sent saga commands carry a new ``event_id`` with an identical payload; the inbox does not catch
    them. Successful outcomes are derived from ``funds_reservations`` / ``balance_movements``; failures that
    depend on mutable state (insufficient funds, frozen account, simulated capture failure) are stored here
    so the answer never flips from "failed" to "succeeded" for the same ``operation_id``.
    """

    class Operation(models.TextChoices):
        RESERVE = "RESERVE"
        CAPTURE = "CAPTURE"
        CREDIT = "CREDIT"

    id = models.BigAutoField(primary_key=True)
    operation = models.CharField(max_length=16, choices=Operation.choices)
    operation_id = models.CharField(max_length=128)
    payment_id = models.UUIDField(db_index=True)
    account_id = models.UUIDField(null=True, blank=True)
    reason_code = models.CharField(max_length=64)
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "funds_operation_failures"
        constraints = [
            models.UniqueConstraint(fields=["operation", "operation_id"], name="uq_operation_failures_operation"),
        ]

    def __str__(self) -> str:
        return f"FundsOperationFailure({self.operation}, {self.operation_id}, {self.reason_code})"
