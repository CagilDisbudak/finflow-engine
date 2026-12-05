"""Reservation / release / capture / credit rules and natural-key idempotency (real PostgreSQL).

Rezervasyon / serbest bırakma / tahsil / alacak kuralları ve doğal anahtar idempotency'si.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from account_helpers import (
    capture_cmd,
    create_account,
    credit_cmd,
    fake_chaos,
    refresh,
    release_cmd,
    reserve_cmd,
)
from django.utils import timezone

from accounts.models import Account, BalanceMovement, FundsOperationFailure, FundsReservation
from accounts.services import funds

pytestmark = pytest.mark.django_db

D = Decimal


def balances(account: Account) -> tuple[Decimal, Decimal]:
    account = refresh(account)
    return account.available_balance, account.reserved_balance


# ------------------------------------------------------------------------------------------ reserve
def test_reserve_moves_available_to_reserved_and_records_everything() -> None:
    account = create_account(available="1000.00")
    cmd = reserve_cmd(account, "250.00")
    reply = funds.reserve_funds(cmd)

    assert reply.event_type == "funds.reserved" and reply.succeeded
    assert reply.payload.amount == D("250.00")
    assert reply.payload.available_balance_after == D("750.00")
    assert reply.payload.saga_id == cmd.saga_id and reply.payload.step == cmd.step
    assert balances(account) == (D("750.00"), D("250.00"))
    reservation = FundsReservation.objects.get(operation_id=cmd.operation_id)
    assert reservation.status == "RESERVED" and reservation.amount == D("250.00")
    assert reservation.id == reply.payload.reservation_id
    assert reservation.payment_id == cmd.payment_id and reservation.saga_id == cmd.saga_id
    # default expiry: now + 15 minutes
    assert timedelta(minutes=14) < reservation.expires_at - timezone.now() <= timedelta(minutes=15)
    movement = BalanceMovement.objects.get(operation_id=cmd.operation_id)
    assert movement.movement_type == "RESERVE"
    assert (movement.available_delta, movement.reserved_delta) == (D("-250"), D("250"))
    assert (movement.available_after, movement.reserved_after) == (D("750"), D("250"))
    assert refresh(account).version == 1


def test_reserve_uses_command_expiry_and_makes_naive_values_aware() -> None:
    account = create_account(available="100")
    aware = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
    funds.reserve_funds(reserve_cmd(account, "1.00", operation_id="op-aware", expires_at=aware))
    funds.reserve_funds(reserve_cmd(account, "1.00", operation_id="op-naive", expires_at=datetime(2030, 1, 1, 12, 0)))
    assert FundsReservation.objects.get(operation_id="op-aware").expires_at == aware
    assert FundsReservation.objects.get(operation_id="op-naive").expires_at == aware


def test_reserve_exact_available_balance_is_allowed() -> None:
    account = create_account(available="100.00")
    assert funds.reserve_funds(reserve_cmd(account, "100.00")).succeeded
    assert balances(account) == (D("0"), D("100"))


@pytest.mark.parametrize(
    "setup,amount,currency,code",
    [
        ({"available": "99.99"}, "100.00", "USD", "INSUFFICIENT_FUNDS"),
        ({"available": "500", "status": "FROZEN"}, "1.00", "USD", "ACCOUNT_NOT_ACTIVE"),
        ({"available": "500", "status": "CLOSED"}, "1.00", "USD", "ACCOUNT_NOT_ACTIVE"),
        ({"available": "500", "currency": "EUR"}, "1.00", "USD", "CURRENCY_MISMATCH"),
    ],
)
def test_reserve_rejections(setup: dict, amount: str, currency: str, code: str) -> None:
    account = create_account(**setup)
    before = balances(account)
    reply = funds.reserve_funds(reserve_cmd(account, amount, currency=currency))
    assert reply.event_type == "funds.reservation_failed" and not reply.succeeded
    assert reply.payload.reason_code == code
    assert reply.payload.account_id == account.id
    assert balances(account) == before
    assert not FundsReservation.objects.exists() and not BalanceMovement.objects.exists()


def test_reserve_on_unknown_account() -> None:
    reply = funds.reserve_funds(reserve_cmd(uuid.uuid4(), "1.00"))
    assert reply.payload.reason_code == "ACCOUNT_NOT_FOUND"


def test_overdraft_policy_allows_down_to_minus_limit_but_not_below() -> None:
    account = create_account(available="50.00", overdraft="100.00")
    assert funds.reserve_funds(reserve_cmd(account, "150.00")).succeeded  # 50 − 150 = −100 = −limit
    assert balances(account) == (D("-100.00"), D("150.00"))
    reply = funds.reserve_funds(reserve_cmd(account, "0.01"))
    assert reply.payload.reason_code == "INSUFFICIENT_FUNDS"
    assert balances(account) == (D("-100.00"), D("150.00"))


def test_reserve_re_sent_with_same_operation_re_emits_original_outcome() -> None:
    account = create_account(available="1000")
    first = funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-1"))
    funds.credit_funds(credit_cmd(account, "5.00"))  # balance changes meanwhile
    again = funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-1"))
    assert again.event_type == "funds.reserved"
    assert again.payload.reservation_id == first.payload.reservation_id
    assert again.payload.available_balance_after == D("900.00")  # original value, not the current 905
    assert balances(account) == (D("905.00"), D("100.00"))
    assert FundsReservation.objects.count() == 1


def test_recorded_reservation_failure_is_sticky() -> None:
    """A failed operation never flips to success when re-sent. / Başarısız işlem tekrar gelince başarılı olmaz."""
    account = create_account(available="10")
    first = funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-poor"))
    assert first.payload.reason_code == "INSUFFICIENT_FUNDS"
    funds.credit_funds(credit_cmd(account, "1000.00"))
    again = funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-poor"))
    assert again.event_type == "funds.reservation_failed" and again.payload.reason_code == "INSUFFICIENT_FUNDS"
    assert not FundsReservation.objects.exists()
    assert FundsOperationFailure.objects.filter(operation="RESERVE", operation_id="op-poor").count() == 1


def test_record_failure_returns_existing_row_on_conflict() -> None:
    cmd = reserve_cmd(uuid.uuid4(), "1.00", operation_id="op-dup")
    first = funds._record_failure("RESERVE", cmd, "op-dup", None, "ACCOUNT_NOT_FOUND", "first")
    second = funds._record_failure("RESERVE", cmd, "op-dup", None, "OTHER", "second")
    assert second.pk == first.pk and second.reason_code == "ACCOUNT_NOT_FOUND"


# ------------------------------------------------------------------------------------------ release
def test_release_returns_reserved_funds() -> None:
    account = create_account(available="300")
    funds.reserve_funds(reserve_cmd(account, "120.00", operation_id="op-r"))
    reply = funds.release_funds(release_cmd("op-r"))
    assert reply.event_type == "funds.released"
    assert reply.payload.released is True and reply.payload.amount == D("120.00")
    assert reply.payload.account_id == account.id and reply.payload.currency == "USD"
    assert balances(account) == (D("300"), D("0"))
    assert FundsReservation.objects.get(operation_id="op-r").status == "RELEASED"
    assert BalanceMovement.objects.get(operation_id="op-r", movement_type="RELEASE").available_delta == D("120")


def test_release_twice_re_emits_original_outcome_without_moving_money() -> None:
    account = create_account(available="300")
    funds.reserve_funds(reserve_cmd(account, "120.00", operation_id="op-r"))
    funds.release_funds(release_cmd("op-r"))
    again = funds.release_funds(release_cmd("op-r"))
    assert again.payload.released is True and again.payload.amount == D("120.00")
    assert balances(account) == (D("300"), D("0"))
    assert BalanceMovement.objects.filter(operation_id="op-r", movement_type="RELEASE").count() == 1


def test_release_without_reservation_is_a_no_op_and_blocks_late_reservation() -> None:
    account = create_account(available="300")
    reply = funds.release_funds(release_cmd("op-early"))
    assert reply.payload.released is False and reply.payload.amount == D("0")
    assert reply.payload.account_id is None and reply.payload.currency is None
    # A re-ordered reserve for the same operation arrives afterwards: it must not reserve funds forever.
    late = funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-early"))
    assert late.event_type == "funds.reservation_failed" and late.payload.reason_code == "RESERVATION_RELEASED"
    assert balances(account) == (D("300"), D("0"))
    # releasing again stays a no-op and does not duplicate the tombstone
    assert funds.release_funds(release_cmd("op-early")).payload.released is False
    assert FundsOperationFailure.objects.filter(operation_id="op-early").count() == 1


def test_release_after_failed_reservation_keeps_original_failure() -> None:
    account = create_account(available="1")
    funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-f"))
    assert funds.release_funds(release_cmd("op-f")).payload.released is False
    failure = FundsOperationFailure.objects.get(operation_id="op-f")
    assert failure.reason_code == "INSUFFICIENT_FUNDS"


def test_release_after_capture_is_refused() -> None:
    source, dest = create_account(available="300"), create_account()
    funds.reserve_funds(reserve_cmd(source, "100.00", operation_id="op-c"))
    funds.capture_funds(capture_cmd("op-c", dest))
    reply = funds.release_funds(release_cmd("op-c"))
    assert reply.payload.released is False and reply.payload.amount == D("0")
    assert reply.payload.account_id == source.id
    assert balances(source) == (D("200"), D("0"))
    assert balances(dest) == (D("100"), D("0"))


def test_release_on_frozen_account_still_returns_funds() -> None:
    account = create_account(available="300")
    funds.reserve_funds(reserve_cmd(account, "100.00", operation_id="op-fr"))
    Account.objects.filter(pk=account.pk).update(status="FROZEN")
    assert funds.release_funds(release_cmd("op-fr")).payload.released is True
    assert balances(account) == (D("300"), D("0"))


# ------------------------------------------------------------------------------------------ capture
def test_capture_into_destination_moves_money_atomically() -> None:
    source, dest = create_account(available="500"), create_account(available="10")
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-t"))
    cmd = capture_cmd("op-t", dest)
    reply = funds.capture_funds(cmd)
    assert reply.event_type == "funds.captured"
    assert reply.payload.source_account_id == source.id and reply.payload.destination_account_id == dest.id
    assert reply.payload.amount == D("200.00") and reply.payload.currency == "USD"
    assert reply.payload.saga_id == cmd.saga_id and reply.payload.step == cmd.step
    assert balances(source) == (D("300"), D("0"))
    assert balances(dest) == (D("210"), D("0"))
    reservation = FundsReservation.objects.get(operation_id="op-t")
    assert reservation.status == "CAPTURED" and reservation.destination_account_id == dest.id
    types = set(BalanceMovement.objects.filter(operation_id="op-t").values_list("movement_type", flat=True))
    assert types == {"RESERVE", "CAPTURE_DEBIT", "CAPTURE_CREDIT"}


def test_capture_without_destination_for_withdrawals() -> None:
    source = create_account(available="500")
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-w"))
    reply = funds.capture_funds(capture_cmd("op-w"))
    assert reply.event_type == "funds.captured" and reply.payload.destination_account_id is None
    assert balances(source) == (D("300"), D("0"))
    assert not BalanceMovement.objects.filter(operation_id="op-w", movement_type="CAPTURE_CREDIT").exists()


def test_capture_from_frozen_source_and_into_frozen_destination_is_allowed() -> None:
    source, dest = create_account(available="500"), create_account(status="FROZEN")
    funds.reserve_funds(reserve_cmd(source, "50.00", operation_id="op-fz"))
    Account.objects.filter(pk=source.pk).update(status="FROZEN")
    assert funds.capture_funds(capture_cmd("op-fz", dest)).event_type == "funds.captured"
    assert balances(dest) == (D("50"), D("0"))


def test_capture_twice_re_emits_without_moving_money_again() -> None:
    source, dest = create_account(available="500"), create_account()
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-t"))
    funds.capture_funds(capture_cmd("op-t", dest))
    again = funds.capture_funds(capture_cmd("op-t", dest))
    assert again.event_type == "funds.captured" and again.payload.destination_account_id == dest.id
    assert balances(source) == (D("300"), D("0"))
    assert balances(dest) == (D("200"), D("0"))


def test_capture_after_release_fails() -> None:
    source, dest = create_account(available="500"), create_account()
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-t"))
    funds.release_funds(release_cmd("op-t"))
    reply = funds.capture_funds(capture_cmd("op-t", dest))
    assert reply.event_type == "funds.capture_failed" and reply.payload.reason_code == "RESERVATION_RELEASED"
    assert balances(source) == (D("500"), D("0")) and balances(dest) == (D("0"), D("0"))


def test_capture_without_reservation_fails() -> None:
    reply = funds.capture_funds(capture_cmd("op-missing", create_account()))
    assert reply.payload.reason_code == "RESERVATION_NOT_FOUND"


def test_capture_into_closed_destination_fails_stays_failed_and_can_be_released() -> None:
    source, dest = create_account(available="500"), create_account(status="CLOSED")
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-t"))
    reply = funds.capture_funds(capture_cmd("op-t", dest))
    assert reply.event_type == "funds.capture_failed" and reply.payload.reason_code == "DESTINATION_CLOSED"
    assert balances(source) == (D("300"), D("200"))
    again = funds.capture_funds(capture_cmd("op-t", dest))
    assert again.payload.reason_code == "DESTINATION_CLOSED"
    # compensation: the saga releases the reservation
    assert funds.release_funds(release_cmd("op-t")).payload.released is True
    assert balances(source) == (D("500"), D("0"))


@pytest.mark.parametrize("case", ["missing", "currency"])
def test_capture_destination_problems(case: str) -> None:
    source = create_account(available="500")
    dest_id = uuid.uuid4() if case == "missing" else create_account(currency="EUR").id
    funds.reserve_funds(reserve_cmd(source, "10.00", operation_id="op-x"))
    reply = funds.capture_funds(capture_cmd("op-x", dest_id))
    expected = "DESTINATION_NOT_FOUND" if case == "missing" else "CURRENCY_MISMATCH"
    assert reply.payload.reason_code == expected
    assert FundsReservation.objects.get(operation_id="op-x").status == "RESERVED"


def test_chaos_fail_capture_simulates_permanent_failure() -> None:
    source, dest = create_account(available="500"), create_account()
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-chaos"))
    reply = funds.capture_funds(capture_cmd("op-chaos", dest), chaos=fake_chaos(fail_capture="1"))
    assert reply.event_type == "funds.capture_failed"
    assert reply.payload.reason_code == "SIMULATED_CAPTURE_FAILURE"
    assert balances(source) == (D("300"), D("200"))
    # the fault is switched off, but a re-sent capture keeps the original (failed) outcome
    again = funds.capture_funds(capture_cmd("op-chaos", dest), chaos=fake_chaos())
    assert again.payload.reason_code == "SIMULATED_CAPTURE_FAILURE"
    assert balances(dest) == (D("0"), D("0"))


def test_chaos_does_not_affect_an_already_captured_reservation() -> None:
    source, dest = create_account(available="500"), create_account()
    funds.reserve_funds(reserve_cmd(source, "1.00", operation_id="op-ok"))
    funds.capture_funds(capture_cmd("op-ok", dest))
    reply = funds.capture_funds(capture_cmd("op-ok", dest), chaos=fake_chaos(fail_capture="1"))
    assert reply.event_type == "funds.captured"


def test_capture_into_the_source_account_itself() -> None:
    account = create_account(available="100")
    funds.reserve_funds(reserve_cmd(account, "40.00", operation_id="op-self"))
    assert funds.capture_funds(capture_cmd("op-self", account)).event_type == "funds.captured"
    assert balances(account) == (D("100"), D("0"))


def test_transition_refuses_a_reservation_that_is_no_longer_reserved() -> None:
    account = create_account(available="100")
    funds.reserve_funds(reserve_cmd(account, "40.00", operation_id="op-tr"))
    reservation = FundsReservation.objects.get(operation_id="op-tr")
    FundsReservation.objects.filter(pk=reservation.pk).update(status="RELEASED")
    with pytest.raises(RuntimeError, match="no longer RESERVED"):
        funds._transition(reservation, "CAPTURED")


# ------------------------------------------------------------------------------------------- credit
def test_credit_adds_to_available_balance() -> None:
    account = create_account(available="10")
    cmd = credit_cmd(account, "90.50")
    reply = funds.credit_funds(cmd)
    assert reply.event_type == "funds.credited" and reply.payload.amount == D("90.50")
    assert reply.payload.account_id == account.id and reply.payload.currency == "USD"
    assert balances(account) == (D("100.50"), D("0"))
    movement = BalanceMovement.objects.get(operation_id=cmd.operation_id)
    assert movement.movement_type == "CREDIT" and movement.available_after == D("100.50")


def test_credit_is_idempotent_by_operation_id() -> None:
    account = create_account(available="0")
    first = funds.credit_funds(credit_cmd(account, "25.00", operation_id="dep-1"))
    again = funds.credit_funds(credit_cmd(account, "25.00", operation_id="dep-1"))
    assert first.event_type == again.event_type == "funds.credited"
    assert again.payload.amount == D("25.00") and again.payload.account_id == account.id
    assert balances(account) == (D("25.00"), D("0"))
    assert BalanceMovement.objects.filter(operation_id="dep-1").count() == 1


def test_credit_frozen_account_is_allowed() -> None:
    account = create_account(status="FROZEN")
    assert funds.credit_funds(credit_cmd(account, "5.00")).succeeded
    assert balances(account) == (D("5"), D("0"))


@pytest.mark.parametrize(
    "setup,currency,code",
    [({"status": "CLOSED"}, "USD", "ACCOUNT_CLOSED"), ({"currency": "GBP"}, "USD", "CURRENCY_MISMATCH")],
)
def test_credit_rejections_are_recorded(setup: dict, currency: str, code: str) -> None:
    account = create_account(**setup)
    reply = funds.credit_funds(credit_cmd(account, "5.00", operation_id="dep-x", currency=currency))
    assert reply.event_type == "funds.credit_failed" and reply.payload.reason_code == code
    again = funds.credit_funds(credit_cmd(account, "5.00", operation_id="dep-x", currency=currency))
    assert again.payload.reason_code == code
    assert balances(account) == (D("0"), D("0"))


def test_credit_unknown_account() -> None:
    reply = funds.credit_funds(credit_cmd(uuid.uuid4(), "5.00"))
    assert reply.payload.reason_code == "ACCOUNT_NOT_FOUND"
