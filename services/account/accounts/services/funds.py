"""Fund reservation, release, capture and credit – the double-spend guard.

Fon rezervasyonu, serbest bırakma, tahsil (capture) ve alacak kaydı – çift harcama koruması.

Every operation runs in **one** database transaction (READ COMMITTED + explicit row locks):
Her işlem **tek** bir veritabanı işleminde çalışır (READ COMMITTED + açık satır kilitleri):

* accounts are locked with ``SELECT … FOR UPDATE``; when two accounts are involved they are locked one by
  one in ascending id order (no deadlocks). / Hesaplar ``SELECT … FOR UPDATE`` ile, ikiden fazlaysa artan
  kimlik sırasıyla kilitlenir.
* reservations are locked before accounts (lock order: reservation → accounts). / Önce rezervasyon, sonra
  hesaplar kilitlenir.
* ``RESERVED → RELEASED | CAPTURED`` is a conditional update (INV-7). / Koşullu güncelleme ile tek geçiş.
* CHECK constraints (INV-6) reject any balance below ``-overdraft_limit`` or a negative reservation total,
  even if application code were wrong. / CHECK kısıtları uygulama hatasına karşı son savunmadır.

Idempotency by natural key / Doğal anahtar ile idempotency:
re-sent saga commands carry a **new** ``event_id`` with an identical payload. The outcome for an
``operation_id`` is therefore derived from stored state (reservation status, balance movements) or from a
recorded failure (``funds_operation_failures``) and re-emitted unchanged – a retried command never moves
money twice and never flips a recorded failure into a success.
Yeniden gönderilen komutlar yeni ``event_id`` taşır; sonuç saklanan durumdan türetilir ve aynen yeniden
yayımlanır – para asla iki kez hareket etmez.

Reservations are never released automatically; expired ones are only reported
(``/internal/v1/reservations/expired``). / Rezervasyonlar asla otomatik serbest bırakılmaz.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from finflow_common.chaos import Chaos
from finflow_common.events.schemas import (
    CaptureFundsCommand,
    CreditFundsCommand,
    FundsCaptured,
    FundsCaptureFailed,
    FundsCredited,
    FundsCreditFailed,
    FundsReleased,
    FundsReservationFailed,
    FundsReserved,
    ReleaseFundsCommand,
    ReserveFundsCommand,
    SagaPayload,
)
from finflow_common.logging import get_logger

from accounts.models import Account, BalanceMovement, FundsOperationFailure, FundsReservation
from accounts.services.common import Reply, apply_movement, lock_account, lock_accounts

log = get_logger(__name__)

ZERO = Decimal("0")

# Reason codes / Hata nedeni kodları
INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
ACCOUNT_NOT_ACTIVE = "ACCOUNT_NOT_ACTIVE"
ACCOUNT_NOT_FOUND = "ACCOUNT_NOT_FOUND"
ACCOUNT_CLOSED = "ACCOUNT_CLOSED"
CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
RESERVATION_NOT_FOUND = "RESERVATION_NOT_FOUND"
RESERVATION_RELEASED = "RESERVATION_RELEASED"
DESTINATION_NOT_FOUND = "DESTINATION_NOT_FOUND"
DESTINATION_CLOSED = "DESTINATION_CLOSED"
SIMULATED_CAPTURE_FAILURE = "SIMULATED_CAPTURE_FAILURE"

Operation = FundsOperationFailure.Operation


# ------------------------------------------------------------------------------------------ helpers
def _saga(cmd: SagaPayload) -> dict:
    """Saga correlation fields copied into every reply. / Her yanıta kopyalanan saga alanları."""
    return {"saga_id": cmd.saga_id, "payment_id": cmd.payment_id, "step": cmd.step}


def _recorded_failure(operation: str, operation_id: str) -> FundsOperationFailure | None:
    return FundsOperationFailure.objects.filter(operation=operation, operation_id=operation_id).first()


def _record_failure(operation: str, cmd: SagaPayload, operation_id: str, account_id: uuid.UUID | None,
                    code: str, reason: str) -> FundsOperationFailure:
    """Persist a rejection so a re-sent command re-emits it. / Reddi kaydeder; tekrar gelen komut aynısını alır.

    Uses a savepoint: if a concurrent duplicate recorded the same failure first, its row wins.
    """
    try:
        with transaction.atomic():
            return FundsOperationFailure.objects.create(
                operation=operation, operation_id=operation_id, payment_id=cmd.payment_id,
                account_id=account_id, reason_code=code, reason=reason,
            )
    except IntegrityError:
        return FundsOperationFailure.objects.get(operation=operation, operation_id=operation_id)


def _transition(reservation: FundsReservation, to_status: str, **fields: object) -> None:
    """Conditional ``RESERVED → to_status`` update (INV-7). / Koşullu durum geçişi (INV-7).

    The row is already locked, so exactly one row must change; anything else means a broken invariant and
    aborts the transaction. / Satır zaten kilitli; tam olarak bir satır değişmelidir.
    """
    changed = FundsReservation.objects.filter(pk=reservation.pk, status=FundsReservation.Status.RESERVED).update(
        status=to_status, updated_at=timezone.now(), **fields
    )
    if changed != 1:
        raise RuntimeError(f"reservation {reservation.operation_id} is no longer RESERVED")
    reservation.status = to_status
    for name, value in fields.items():
        setattr(reservation, name, value)


def _lock_reservation(operation_id: str) -> FundsReservation | None:
    return FundsReservation.objects.select_for_update().filter(operation_id=operation_id).first()


# ------------------------------------------------------------------------------------------ reserve
def _reserved_reply(cmd: ReserveFundsCommand, reservation: FundsReservation) -> Reply:
    """Re-emit ``funds.reserved`` for an existing reservation (original values). / Orijinal sonucu yeniden üret."""
    available_after = (
        BalanceMovement.objects.filter(operation_id=reservation.operation_id,
                                       movement_type=BalanceMovement.Type.RESERVE)
        .values_list("available_after", flat=True)
        .first()
    )
    if available_after is None:  # pragma: no cover - a reservation is always created with its movement
        available_after = Account.objects.values_list("available_balance", flat=True).get(pk=reservation.account_id)
    return Reply("funds.reserved", FundsReserved(
        **_saga(cmd), operation_id=reservation.operation_id, reservation_id=reservation.id,
        account_id=reservation.account_id, amount=reservation.amount, currency=reservation.currency,
        available_balance_after=available_after,
    ))


def _reservation_failed(cmd: ReserveFundsCommand, failure: FundsOperationFailure) -> Reply:
    return Reply("funds.reservation_failed", FundsReservationFailed(
        **_saga(cmd), operation_id=cmd.operation_id, account_id=cmd.account_id,
        reason_code=failure.reason_code, reason=failure.reason,
    ))


def _reservation_rejection(account: Account | None, cmd: ReserveFundsCommand) -> tuple[str, str] | None:
    """Business rules for a reservation (account row is locked). / Rezervasyon iş kuralları (hesap kilitli)."""
    if account is None:
        return ACCOUNT_NOT_FOUND, "Account not found"
    if account.status != Account.Status.ACTIVE:
        return ACCOUNT_NOT_ACTIVE, f"Account is {account.status}"
    if account.currency != cmd.currency:
        return CURRENCY_MISMATCH, f"Account currency is {account.currency}, payment currency is {cmd.currency}"
    # Overdraft policy / kredili mevduat kuralı: available − amount must stay ≥ −overdraft_limit.
    if account.available_balance - cmd.amount < -account.overdraft_limit:
        return INSUFFICIENT_FUNDS, "Insufficient available balance"
    return None


def _expiry(cmd: ReserveFundsCommand) -> datetime:
    """Command value or now + TTL, always timezone-aware. / Komut değeri veya şimdi + TTL."""
    if cmd.expires_at is None:
        return timezone.now() + timedelta(seconds=settings.RESERVATION_TTL_SECONDS)
    if timezone.is_naive(cmd.expires_at):
        return cmd.expires_at.replace(tzinfo=UTC)
    return cmd.expires_at


def reserve_funds(cmd: ReserveFundsCommand) -> Reply:
    """Move ``amount`` from available to reserved and create the reservation.

    ``amount`` tutarını kullanılabilir bakiyeden rezerve bakiyeye taşır ve rezervasyonu oluşturur.

    The account row lock serialises every reservation on the account, so concurrent reservations can
    never spend the same funds (no double spending, no lost updates). An existing reservation or recorded
    failure for ``operation_id`` is re-emitted instead of being applied again.
    Hesap satır kilidi, aynı hesaptaki tüm rezervasyonları sıraya koyar; aynı fon iki kez harcanamaz.
    """
    with transaction.atomic():
        account = lock_account(cmd.account_id)
        # Checked after the lock: a concurrent duplicate that held the lock has committed by now.
        existing = FundsReservation.objects.filter(operation_id=cmd.operation_id).first()
        if existing is not None:
            return _reserved_reply(cmd, existing)
        failure = _recorded_failure(Operation.RESERVE, cmd.operation_id)
        if failure is not None:
            return _reservation_failed(cmd, failure)

        rejection = _reservation_rejection(account, cmd)
        if rejection is not None:
            failure = _record_failure(Operation.RESERVE, cmd, cmd.operation_id, cmd.account_id, *rejection)
            return _reservation_failed(cmd, failure)

        assert account is not None
        movement = apply_movement(
            account, movement_type=BalanceMovement.Type.RESERVE,
            available_delta=-cmd.amount, reserved_delta=cmd.amount,
            operation_id=cmd.operation_id, payment_id=cmd.payment_id,
        )
        reservation = FundsReservation.objects.create(
            operation_id=cmd.operation_id, payment_id=cmd.payment_id, saga_id=cmd.saga_id, account=account,
            amount=cmd.amount, currency=cmd.currency, expires_at=_expiry(cmd),
        )
        log.info("funds_reserved", operation_id=cmd.operation_id, account_id=str(account.id),
                 amount=str(cmd.amount))
        return Reply("funds.reserved", FundsReserved(
            **_saga(cmd), operation_id=cmd.operation_id, reservation_id=reservation.id, account_id=account.id,
            amount=cmd.amount, currency=cmd.currency, available_balance_after=movement.available_after,
        ))


# ------------------------------------------------------------------------------------------ release
def _released_reply(cmd: ReleaseFundsCommand, reservation: FundsReservation | None, released: bool) -> Reply:
    payload: dict = {**_saga(cmd), "operation_id": cmd.operation_id, "released": released}
    if reservation is not None:
        payload.update(account_id=reservation.account_id, currency=reservation.currency,
                       amount=reservation.amount if released else ZERO)
    return Reply("funds.released", FundsReleased(**payload))


def release_funds(cmd: ReleaseFundsCommand) -> Reply:
    """``RESERVED → RELEASED``: reserved funds go back to available. / Rezerve fon kullanılabilire döner.

    * nothing reserved → ``released=false`` and a tombstone, so a late/re-ordered reserve command for the
      same operation is refused (it would otherwise leave funds reserved forever);
      hiç rezervasyon yoksa ``released=false`` + geç gelen rezervasyonu engelleyen kayıt;
    * already captured → ``released=false`` (captured money is never un-captured here);
    * already released → original ``released=true`` outcome re-emitted.
    """
    with transaction.atomic():
        reservation = _lock_reservation(cmd.operation_id)
        if reservation is None:
            if _recorded_failure(Operation.RESERVE, cmd.operation_id) is None:
                _record_failure(Operation.RESERVE, cmd, cmd.operation_id, None, RESERVATION_RELEASED,
                                "Operation was released before any funds were reserved")
            return _released_reply(cmd, None, released=False)
        if reservation.status == FundsReservation.Status.RELEASED:
            return _released_reply(cmd, reservation, released=True)
        if reservation.status == FundsReservation.Status.CAPTURED:
            return _released_reply(cmd, reservation, released=False)

        account = lock_account(reservation.account_id)
        assert account is not None  # accounts are never deleted (PROTECT)
        _transition(reservation, FundsReservation.Status.RELEASED)
        apply_movement(
            account, movement_type=BalanceMovement.Type.RELEASE,
            available_delta=reservation.amount, reserved_delta=-reservation.amount,
            operation_id=reservation.operation_id, payment_id=reservation.payment_id,
        )
        log.info("funds_released", operation_id=cmd.operation_id, account_id=str(account.id))
        return _released_reply(cmd, reservation, released=True)


# ------------------------------------------------------------------------------------------ capture
def _captured_reply(cmd: CaptureFundsCommand, reservation: FundsReservation) -> Reply:
    return Reply("funds.captured", FundsCaptured(
        **_saga(cmd), operation_id=reservation.operation_id, source_account_id=reservation.account_id,
        destination_account_id=reservation.destination_account_id, amount=reservation.amount,
        currency=reservation.currency, destination_amount=cmd.destination_amount,
        destination_currency=cmd.destination_currency,
    ))


def _capture_failed(cmd: CaptureFundsCommand, code: str, reason: str) -> Reply:
    return Reply("funds.capture_failed", FundsCaptureFailed(
        **_saga(cmd), operation_id=cmd.operation_id, reason_code=code, reason=reason,
    ))


def _record_capture_failure(cmd: CaptureFundsCommand, reservation: FundsReservation, code: str,
                            reason: str) -> Reply:
    failure = _record_failure(Operation.CAPTURE, cmd, cmd.operation_id, reservation.account_id, code, reason)
    log.warning("funds_capture_failed", operation_id=cmd.operation_id, reason_code=failure.reason_code)
    return _capture_failed(cmd, failure.reason_code, failure.reason)


def capture_funds(cmd: CaptureFundsCommand, chaos: Chaos | None = None) -> Reply:
    """``RESERVED → CAPTURED``: the reserved amount leaves the source and (optionally) credits the destination.

    ``RESERVED → CAPTURED``: rezerve tutar kaynaktan düşer ve (varsa) hedef hesaba alacak kaydedilir.

    Source ``reserved_balance -= amount``; destination ``available_balance += amount``. Both accounts are
    locked in ascending id order inside the same transaction, so the transfer is atomic. A destination that
    was closed meanwhile yields ``DESTINATION_CLOSED`` (the saga then compensates: ledger reversal + release).
    Kaynak ve hedef aynı işlemde, artan kimlik sırasıyla kilitlenir; transfer atomiktir.
    """
    with transaction.atomic():
        reservation = _lock_reservation(cmd.operation_id)
        if reservation is None:
            return _capture_failed(cmd, RESERVATION_NOT_FOUND, "No reservation exists for this operation")
        if reservation.status == FundsReservation.Status.CAPTURED:
            return _captured_reply(cmd, reservation)
        if reservation.status == FundsReservation.Status.RELEASED:
            return _capture_failed(cmd, RESERVATION_RELEASED, "Reservation was already released")
        failure = _recorded_failure(Operation.CAPTURE, cmd.operation_id)
        if failure is not None:
            return _capture_failed(cmd, failure.reason_code, failure.reason)
        if chaos is not None and chaos.active("fail_capture"):
            return _record_capture_failure(cmd, reservation, SIMULATED_CAPTURE_FAILURE,
                                           "Capture failed (simulated failure injection)")

        if (cmd.destination_amount is None) != (cmd.destination_currency is None):
            return _record_capture_failure(cmd, reservation, CURRENCY_MISMATCH,
                                           "destination_amount and destination_currency must be given together")
        # FX: the reservation leaves the source in its currency, the destination gets the converted amount.
        # Döviz: rezervasyon kaynaktan kendi para biriminde düşer, hedefe çevrilmiş tutar geçer.
        credit_amount = cmd.destination_amount if cmd.destination_amount is not None else reservation.amount
        credit_currency = cmd.destination_currency or reservation.currency
        destination_id = cmd.destination_account_id
        locked = lock_accounts([reservation.account_id, *([destination_id] if destination_id else [])])
        source = locked[reservation.account_id]
        destination: Account | None = None
        if destination_id is not None:
            destination = locked.get(destination_id)
            if destination is None:
                return _record_capture_failure(cmd, reservation, DESTINATION_NOT_FOUND,
                                               "Destination account not found")
            if destination.status == Account.Status.CLOSED:
                return _record_capture_failure(cmd, reservation, DESTINATION_CLOSED, "Destination account is closed")
            if destination.currency != credit_currency:
                return _record_capture_failure(
                    cmd, reservation, CURRENCY_MISMATCH,
                    f"Destination currency is {destination.currency}, credit currency is {credit_currency}",
                )

        _transition(reservation, FundsReservation.Status.CAPTURED, destination_account_id=destination_id)
        apply_movement(
            source, movement_type=BalanceMovement.Type.CAPTURE_DEBIT,
            available_delta=ZERO, reserved_delta=-reservation.amount,
            operation_id=reservation.operation_id, payment_id=reservation.payment_id,
        )
        if destination is not None:
            apply_movement(
                destination, movement_type=BalanceMovement.Type.CAPTURE_CREDIT,
                available_delta=credit_amount, reserved_delta=ZERO,
                operation_id=reservation.operation_id, payment_id=reservation.payment_id,
            )
        log.info("funds_captured", operation_id=cmd.operation_id, source=str(source.id),
                 destination=str(destination_id) if destination_id else None)
        return _captured_reply(cmd, reservation)


# ------------------------------------------------------------------------------------------- credit
def _credit_failed(cmd: CreditFundsCommand, failure: FundsOperationFailure) -> Reply:
    return Reply("funds.credit_failed", FundsCreditFailed(
        **_saga(cmd), operation_id=cmd.operation_id, account_id=cmd.account_id,
        reason_code=failure.reason_code, reason=failure.reason,
    ))


def _credit_rejection(account: Account | None, cmd: CreditFundsCommand) -> tuple[str, str] | None:
    if account is None:
        return ACCOUNT_NOT_FOUND, "Account not found"
    if account.status == Account.Status.CLOSED:
        return ACCOUNT_CLOSED, "Account is closed"
    if account.currency != cmd.currency:
        return CURRENCY_MISMATCH, f"Account currency is {account.currency}, payment currency is {cmd.currency}"
    return None


def credit_funds(cmd: CreditFundsCommand) -> Reply:
    """Credit ``amount`` to the available balance (deposits, withdrawal reversals).

    Kullanılabilir bakiyeye alacak kaydeder (para yatırma, para çekme iadesi).

    Idempotent by ``operation_id``: ``UNIQUE(operation_id, movement_type)`` on ``balance_movements`` makes a
    second CREDIT for the same operation impossible; a re-sent command re-emits the original ``funds.credited``.
    Frozen accounts can still receive credits; only closed accounts are rejected.
    ``operation_id`` ile idempotenttir; dondurulmuş hesaplar alacak alabilir, kapalı hesaplar alamaz.
    """
    with transaction.atomic():
        account = lock_account(cmd.account_id)
        existing = (BalanceMovement.objects.select_related("account")
                    .filter(operation_id=cmd.operation_id, movement_type=BalanceMovement.Type.CREDIT).first())
        if existing is not None:
            return Reply("funds.credited", FundsCredited(
                **_saga(cmd), operation_id=existing.operation_id, account_id=existing.account_id,
                amount=existing.available_delta, currency=existing.account.currency,
            ))
        failure = _recorded_failure(Operation.CREDIT, cmd.operation_id)
        if failure is not None:
            return _credit_failed(cmd, failure)

        rejection = _credit_rejection(account, cmd)
        if rejection is not None:
            failure = _record_failure(Operation.CREDIT, cmd, cmd.operation_id, cmd.account_id, *rejection)
            return _credit_failed(cmd, failure)

        assert account is not None
        apply_movement(
            account, movement_type=BalanceMovement.Type.CREDIT,
            available_delta=cmd.amount, reserved_delta=ZERO,
            operation_id=cmd.operation_id, payment_id=cmd.payment_id,
        )
        log.info("funds_credited", operation_id=cmd.operation_id, account_id=str(account.id), amount=str(cmd.amount))
        return Reply("funds.credited", FundsCredited(
            **_saga(cmd), operation_id=cmd.operation_id, account_id=account.id, amount=cmd.amount,
            currency=account.currency,
        ))
