"""Concurrency proofs against real PostgreSQL (separate connections per thread, real commits).

Gerçek PostgreSQL üzerinde eşzamanlılık kanıtları (her thread kendi bağlantısı, gerçek commit'ler).

These are transactional tests: every thread runs the same code path as the Kafka worker (inbox claim +
row locks + outbox in one transaction) and commits for real, so lock contention is genuine.
Her thread Kafka worker ile aynı kod yolunu çalıştırır ve gerçekten commit eder.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from account_helpers import (
    capture_cmd,
    create_account,
    credit_cmd,
    envelope,
    outbox_envelopes,
    refresh,
    release_cmd,
    reserve_cmd,
)
from django.db import connection, transaction

from accounts.consumers import handle_command
from accounts.models import Account, BalanceMovement, FundsReservation
from accounts.services import funds, lifecycle
from accounts.services.common import lock_account

pytestmark = pytest.mark.django_db(transaction=True)

D = Decimal


def run_concurrently(tasks: list[Callable[[], Any]]) -> list[Any]:
    """Start all tasks at the same instant (barrier); each thread closes its own DB connection.

    Tüm görevleri aynı anda başlatır; her thread kendi veritabanı bağlantısını kapatır.
    """
    barrier = threading.Barrier(len(tasks))
    results: list[Any] = [None] * len(tasks)

    def worker(index: int, task: Callable[[], Any]) -> None:
        try:
            barrier.wait(timeout=30)
            results[index] = task()
        except BaseException as exc:  # noqa: BLE001 - surfaced to the test
            results[index] = exc
        finally:
            connection.close()

    threads = [threading.Thread(target=worker, args=(i, t)) for i, t in enumerate(tasks)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    errors = [r for r in results if isinstance(r, BaseException)]
    assert not errors, errors
    return results


def test_twenty_concurrent_reservations_never_overspend() -> None:
    """20 × 100.00 against 1,000.00 at the same time → exactly 10 succeed. / Tam olarak 10 tanesi başarılı."""
    account = create_account(available="1000.00")
    commands = [reserve_cmd(account, "100.00") for _ in range(20)]
    replies = run_concurrently([
        (lambda c=c: handle_command(envelope("account.reserve_funds", c), type(c), funds.reserve_funds))
        for c in commands
    ])

    succeeded = [r for r in replies if r.event_type == "funds.reserved"]
    failed = [r for r in replies if r.event_type == "funds.reservation_failed"]
    assert len(succeeded) == 10 and len(failed) == 10
    assert {r.payload.reason_code for r in failed} == {"INSUFFICIENT_FUNDS"}

    account = refresh(account)
    assert account.available_balance == D("0.00")
    assert account.reserved_balance == D("1000.00")
    assert account.version == 10
    assert FundsReservation.objects.filter(status="RESERVED").count() == 10
    # never negative at any point: every recorded "after" value is >= 0 and the deltas add up exactly
    movements = list(BalanceMovement.objects.filter(account=account))
    assert len(movements) == 10
    assert all(m.available_after >= 0 and m.reserved_after >= 0 for m in movements)
    assert sorted(m.available_after for m in movements) == [D(100 * i) for i in range(10)]
    assert sum(m.available_delta for m in movements) == D("-1000.00")
    assert len(outbox_envelopes("funds.reserved")) == 10
    assert len(outbox_envelopes("funds.reservation_failed")) == 10


@pytest.mark.parametrize("iteration", range(5))
def test_concurrent_capture_and_release_of_one_reservation_exactly_one_wins(iteration: int) -> None:
    source, dest = create_account(available="500.00"), create_account(available="0")
    funds.reserve_funds(reserve_cmd(source, "200.00", operation_id="op-race"))

    capture, release = run_concurrently([
        lambda: funds.capture_funds(capture_cmd("op-race", dest)),
        lambda: funds.release_funds(release_cmd("op-race")),
    ])
    captured = capture.event_type == "funds.captured"
    released = release.payload.released
    assert captured != released, (capture, release)  # exactly one winner / tam olarak bir kazanan

    source, dest = refresh(source), refresh(dest)
    reservation = FundsReservation.objects.get(operation_id="op-race")
    if captured:
        assert reservation.status == "CAPTURED"
        assert (source.available_balance, source.reserved_balance, dest.available_balance) == (D("300"), 0, D("200"))
    else:
        assert reservation.status == "RELEASED"
        assert capture.payload.reason_code == "RESERVATION_RELEASED"
        assert (source.available_balance, source.reserved_balance, dest.available_balance) == (D("500"), 0, 0)
    # total money is conserved / toplam para korunur
    assert source.available_balance + source.reserved_balance + dest.available_balance == D("500.00")


def test_duplicate_reserve_commands_racing_create_one_reservation() -> None:
    account = create_account(available="1000.00")
    cmd = reserve_cmd(account, "300.00", operation_id="op-dup")
    replies = run_concurrently([
        (lambda: handle_command(envelope("account.reserve_funds", cmd), type(cmd), funds.reserve_funds))
        for _ in range(6)
    ])
    assert {r.event_type for r in replies} == {"funds.reserved"}
    assert len({r.payload.reservation_id for r in replies}) == 1
    account = refresh(account)
    assert (account.available_balance, account.reserved_balance) == (D("700.00"), D("300.00"))


def test_duplicate_credit_commands_racing_credit_once() -> None:
    account = create_account(available="0")
    cmd = credit_cmd(account, "40.00", operation_id="dep-race")
    replies = run_concurrently([
        (lambda: handle_command(envelope("account.credit_funds", cmd), type(cmd), funds.credit_funds))
        for _ in range(6)
    ])
    assert {r.event_type for r in replies} == {"funds.credited"}
    assert refresh(account).available_balance == D("40.00")
    assert BalanceMovement.objects.filter(operation_id="dep-race").count() == 1


def test_opposite_direction_captures_do_not_deadlock() -> None:
    """A→B and B→A captures lock both accounts in id order, so they cannot deadlock.

    A→B ve B→A tahsilleri hesapları kimlik sırasıyla kilitler; kilitlenme oluşmaz.
    """
    a, b = create_account(available="1000"), create_account(available="1000")
    pairs = []
    for i in range(10):
        src, dst = (a, b) if i % 2 == 0 else (b, a)
        op = f"op-x-{i}"
        funds.reserve_funds(reserve_cmd(src, "10.00", operation_id=op))
        pairs.append((op, dst))
    replies = run_concurrently([(lambda op=op, dst=dst: funds.capture_funds(capture_cmd(op, dst)))
                                for op, dst in pairs])
    assert {r.event_type for r in replies} == {"funds.captured"}
    a, b = refresh(a), refresh(b)
    assert (a.available_balance, a.reserved_balance, b.available_balance, b.reserved_balance) == (
        D("1000"), 0, D("1000"), 0)


def test_close_and_reservation_race_never_closes_an_account_with_money() -> None:
    """Close and reserve serialise on the account row lock. / Kapatma ve rezervasyon satır kilidinde sıralanır."""
    from finflow_common.auth.principal import Principal
    from finflow_common.errors import ApiError
    from finflow_common.events.schemas import Role

    for _ in range(5):
        account = create_account(available="0")
        operator = Principal(user_id=account.customer_id, role=Role.OPERATOR)
        funds.credit_funds(credit_cmd(account, "10.00"))

        def close(acc: Account = account, who: Principal = operator) -> str:
            try:
                lifecycle.change_status(who, acc.id, "close")
                return "closed"
            except ApiError as exc:
                return str(exc.code)

        def reserve_all(acc: Account = account) -> str:
            return funds.reserve_funds(reserve_cmd(acc, "10.00")).event_type

        close_result, reserve_result = run_concurrently([close, reserve_all])
        account = refresh(account)
        assert close_result == "BUSINESS_RULE_VIOLATION"  # balance is never zero: 10 available or 10 reserved
        assert reserve_result == "funds.reserved"
        assert account.status == "ACTIVE"
        assert account.available_balance + account.reserved_balance == D("10.00")


def test_row_locks_require_a_transaction() -> None:
    account = create_account()
    assert not transaction.get_connection().in_atomic_block
    with pytest.raises(RuntimeError, match="transaction"):
        lock_account(account.id)
    with transaction.atomic():
        assert lock_account(account.id) == account
