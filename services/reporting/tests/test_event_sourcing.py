"""Event-sourced account model: fold, idempotency, snapshots, time travel, backfill, API, reconciliation.

Olay kaynaklı hesap modeli: katlama, idempotency, anlık görüntüler, zamanda yolculuk, geri doldurma, API, mutabakat."""

from __future__ import annotations

import random
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest

from finflow_common.events.schemas import Role

from projections import event_sourcing as es
from projections.models import AccountEvent, AccountSnapshot, AccountStreamHead
from tests.factories import T0, _env, account_created, account_status_changed, deliver

pytestmark = pytest.mark.django_db

SAGA = {"step": "RESERVE_FUNDS"}


def _saga(pid: uuid.UUID, **payload) -> dict:
    return {"saga_id": uuid.uuid4(), "payment_id": pid, **SAGA, **payload}


def credited(acc, amount, *, at=T0, currency="USD"):
    pid = uuid.uuid4()
    return _env("funds.credited", _saga(pid, step="CREDIT_FUNDS", operation_id=f"op-{pid}", account_id=acc,
                                        amount=amount, currency=currency),
                key=str(pid), producer="account-service", occurred_at=at)


def reserved(acc, amount, pid, *, at=T0):
    return _env("funds.reserved", _saga(pid, operation_id=f"res-{pid}", reservation_id=uuid.uuid4(), account_id=acc,
                                        amount=amount, currency="USD", available_balance_after="0"),
                key=str(pid), producer="account-service", occurred_at=at)


def released(acc, amount, pid, *, done=True, at=T0):
    return _env("funds.released", _saga(pid, step="RELEASE_FUNDS", operation_id=f"rel-{pid}", account_id=acc,
                                        amount=amount, currency="USD", released=done),
                key=str(pid), producer="account-service", occurred_at=at)


def captured(src, dst, amount, pid, *, at=T0, dst_amount=None, dst_currency=None):
    return _env("funds.captured", _saga(pid, step="CAPTURE_FUNDS", operation_id=f"cap-{pid}", source_account_id=src,
                                        destination_account_id=dst, amount=amount, currency="USD",
                                        destination_amount=dst_amount, destination_currency=dst_currency),
                key=str(pid), producer="account-service", occurred_at=at)


def state(acc, at=None):
    replay = es.state_at(acc, at)
    assert replay is not None
    return replay


# ------------------------------------------------------------------------------------------------ fold
def test_deposit_and_transfer_fold_into_balances():
    alice, a, b = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    deliver(account_created(a, alice))
    deliver(account_created(b, uuid.uuid4()))
    deliver(credited(a, "1000.00"))
    pid = uuid.uuid4()
    deliver(reserved(a, "200.00", pid))
    mid = state(a).state
    assert (mid.available, mid.reserved, mid.balance) == (Decimal("800.00"), Decimal("200.00"), Decimal("1000.00"))
    deliver(captured(a, b, "200.00", pid))
    sa, sb = state(a).state, state(b).state
    assert (sa.available, sa.reserved, sa.balance) == (Decimal("800.00"), Decimal("0.00"), Decimal("800.00"))
    assert (sb.available, sb.reserved) == (Decimal("200.00"), Decimal("0"))
    assert sa.status == "ACTIVE" and sa.currency == "USD" and sa.version == 4


def test_release_returns_the_reservation_and_a_no_op_release_adds_nothing():
    a, pid = uuid.uuid4(), uuid.uuid4()
    deliver(credited(a, "100.00"))
    deliver(reserved(a, "60.00", pid))
    deliver(released(a, "60.00", pid))
    deliver(released(a, "0", uuid.uuid4(), done=False))
    s = state(a).state
    assert (s.available, s.reserved) == (Decimal("100.00"), Decimal("0.00"))
    assert AccountEvent.objects.filter(account_id=a).count() == 3


def test_out_of_order_topics_give_the_same_state():
    """capture (funds.captured) may arrive before reserve (funds.reserved): sums do not care about the order."""
    a, b, pid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    deliver(captured(a, b, "50.00", pid))
    deliver(credited(a, "80.00"))
    deliver(reserved(a, "50.00", pid))
    s = state(a).state
    assert (s.available, s.reserved) == (Decimal("30.00"), Decimal("0.00"))


def test_fx_capture_credits_the_destination_in_its_own_currency():
    a, b, pid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    deliver(account_created(b, uuid.uuid4(), currency="EUR"))
    deliver(captured(a, b, "100.00", pid, dst_amount="91.54", dst_currency="EUR"))
    s = state(b).state
    assert (s.available, s.currency) == (Decimal("91.54"), "EUR")


def test_the_same_event_is_appended_once():
    a = uuid.uuid4()
    env = credited(a, "10.00")
    es.record_account_events(env)
    es.record_account_events(env)
    assert AccountEvent.objects.filter(account_id=a).count() == 1
    assert AccountStreamHead.objects.get(account_id=a).last_seq == 1


def test_a_resent_command_reply_with_a_new_event_id_counts_once():
    """The saga re-sends a timed-out command with a new event id; the idempotent account service answers again with
    a new event id but the same operation – the movement must be counted once (found by reconciliation).
    Saga zaman aşımında komutu yeni event id ile yeniden gönderir; hesap servisi aynı operasyon için yeni event id
    ile tekrar yanıt verir – hareket bir kez sayılmalı."""
    a, b, pid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    deliver(credited(a, "100.00"))
    first = reserved(a, "30.00", pid)
    deliver(first)
    deliver(first.model_copy(update={"event_id": uuid.uuid4()}))  # re-emitted reply / yeniden yayımlanan yanıt
    cap = captured(a, b, "30.00", pid)
    deliver(cap)
    deliver(cap.model_copy(update={"event_id": uuid.uuid4()}))
    sa, sb = state(a).state, state(b).state
    assert (sa.available, sa.reserved) == (Decimal("70.00"), Decimal("0.00"))
    assert sb.available == Decimal("30.00")


def test_status_is_last_writer_wins_by_event_time():
    a, owner = uuid.uuid4(), uuid.uuid4()
    deliver(account_created(a, owner))
    deliver(account_status_changed(a, owner, "FROZEN", "ACTIVE", changed_at=T0 + timedelta(hours=2)))
    deliver(account_status_changed(a, owner, "ACTIVE", "FROZEN", changed_at=T0 + timedelta(hours=1)))
    # Both facts are in the stream, but the older one (delivered last) does not win.
    # İki olgu da akışta; ancak daha eski olan (en son gelen) kazanmaz.
    assert AccountEvent.objects.filter(account_id=a, kind="STATUS").count() == 2
    assert state(a).state.status == "ACTIVE"
    assert state(a, T0 + timedelta(hours=1, minutes=30)).state.status == "FROZEN"


# ------------------------------------------------------------------------------------------- snapshots
def test_snapshot_every_n_events_and_replay_only_the_tail():
    a = uuid.uuid4()
    for i in range(60):
        deliver(credited(a, "1.00", at=T0 + timedelta(minutes=i)))
    assert list(AccountSnapshot.objects.filter(account_id=a).order_by("seq").values_list("seq", flat=True)) == [
        es.SNAPSHOT_EVERY, 2 * es.SNAPSHOT_EVERY]
    replay = state(a)
    assert replay.state.available == Decimal("60.00")
    assert replay.snapshot_seq == 50 and replay.replayed == 10


def test_time_travel_ignores_snapshots_that_contain_later_events(monkeypatch):
    """Snapshot@2 holds events at t1 and t3; "as of t2.5" must not use it and must include t2 (arrived third).
    Anlık görüntü t1 ve t3 olaylarını içerir; "t2.5 anı" onu kullanmamalı ve t2'yi (üçüncü gelen) içermeli."""
    monkeypatch.setattr(es, "SNAPSHOT_EVERY", 2)
    a = uuid.uuid4()
    t = [T0 + timedelta(hours=h) for h in (1, 2, 3)]
    deliver(credited(a, "1.00", at=t[0]))
    deliver(credited(a, "100.00", at=t[2]))
    deliver(credited(a, "10.00", at=t[1]))
    assert AccountSnapshot.objects.filter(account_id=a).count() == 1
    past = state(a, T0 + timedelta(hours=2, minutes=30))
    assert past.state.available == Decimal("11.00") and past.snapshot_seq == 0
    assert state(a, t[0]).state.available == Decimal("1.00")
    assert state(a).state.available == Decimal("111.00")


def test_rebuilt_snapshots_give_identical_states():
    a = uuid.uuid4()
    for i in range(30):
        deliver(credited(a, f"{i + 1}.00", at=T0 + timedelta(seconds=i)))
    before = state(a).state.to_json()
    assert es.rebuild_snapshots(a) == 1
    assert state(a).state.to_json() == before


def test_bulk_current_balances_equal_the_per_account_fold():
    rng = random.Random(7)
    accounts = [uuid.uuid4() for _ in range(4)]
    for acc in accounts:
        deliver(credited(acc, "500.00"))
    for _ in range(120):
        src, dst = rng.sample(accounts, 2)
        pid, amount = uuid.uuid4(), f"{rng.randint(1, 9)}.00"
        deliver(reserved(src, amount, pid))
        if rng.random() < 0.7:
            deliver(captured(src, dst, amount, pid))
        elif rng.random() < 0.5:
            deliver(released(src, amount, pid))
    bulk = es.current_balances()
    for acc in accounts:
        s = state(acc).state
        assert (bulk[str(acc)]["available"], bulk[str(acc)]["reserved"]) == (s.available, s.reserved)
    assert AccountSnapshot.objects.exists()


def test_backfill_from_the_event_log_rebuilds_the_streams():
    a, b, pid = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    deliver(account_created(a, uuid.uuid4()))
    deliver(credited(a, "70.00"))
    deliver(reserved(a, "20.00", pid))
    deliver(captured(a, b, "20.00", pid))
    expected = {acc: state(acc).state.to_json() for acc in (a, b)}
    AccountEvent.objects.all().delete()
    AccountStreamHead.objects.all().delete()
    AccountSnapshot.objects.all().delete()
    assert es.backfill_from_event_log() == 5
    assert es.backfill_from_event_log() == 0  # idempotent
    for acc, data in expected.items():
        got = state(acc).state.to_json()
        assert (got["available"], got["reserved"], got["version"]) == (data["available"], data["reserved"],
                                                                         data["version"])


# ------------------------------------------------------------------------------------------------ API
def test_account_state_api_for_owner_staff_and_strangers(client_for):
    alice, acc = uuid.uuid4(), uuid.uuid4()
    deliver(account_created(acc, alice))
    deliver(credited(acc, "40.00", at=T0 + timedelta(hours=1)))
    deliver(credited(acc, "2.00", at=T0 + timedelta(hours=3)))
    url = f"/api/v1/reports/accounts/{acc}/state"
    owner = client_for(Role.CUSTOMER, user_id=alice).get(url)
    assert owner.status_code == 200, owner.content
    assert owner.json()["balance"] == "42.0000" and owner.json()["version"] == 3
    past = client_for(Role.ADMIN).get(url, {"at": (T0 + timedelta(hours=2)).isoformat()})
    assert past.json()["available"] == "40.0000" and past.json()["as_of"] is not None
    assert client_for(Role.CUSTOMER, user_id=uuid.uuid4()).get(url).status_code == 404
    events = client_for(Role.CUSTOMER, user_id=alice).get(f"/api/v1/reports/accounts/{acc}/events").json()["items"]
    assert [e["kind"] for e in events] == ["CREDITED", "CREDITED", "OPENED"]


# ------------------------------------------------------------------------------------- reconciliation
def test_reconciliation_compares_the_model_with_the_account_service():
    from tests.test_reconciliation import FakeSystem, checks, discrepancies

    system = FakeSystem()
    a, b = uuid.UUID(system.acc_a), uuid.UUID(system.acc_b)
    pid = uuid.uuid4()
    deliver(credited(a, "1000.00"))
    deliver(reserved(a, "100.00", pid))
    deliver(credited(b, "500.00"))
    report = system.run()
    assert checks(report)["event_sourced_balances"] == "PASS", report.checks["event_sourced_balances"]
    assert report.checks["event_sourced_balances"]["details"]["streams"] == 2

    system.accounts[1]["available_balance"] = "450.00"  # the account service moved, no event reached us
    report = system.run()
    found = discrepancies(report, "event_sourced_balances")
    assert checks(report)["event_sourced_balances"] == "FAIL"
    assert [(d.resource_id, d.severity, d.actual) for d in found] == [
        (str(b), "HIGH", "500.00 / 0.00")]


def test_missing_history_is_corrected_by_an_auditable_fact_not_by_rewriting():
    """History no event source holds any more: an operator appends ADJUSTED from a report (dry run first, idempotent).
    Hiçbir olay kaynağında kalmamış geçmiş: operatör rapordan ADJUSTED ekler (önce önizleme, idempotent)."""
    from tests.test_reconciliation import FakeSystem, checks

    system = FakeSystem()
    a, b = uuid.UUID(system.acc_a), uuid.UUID(system.acc_b)
    deliver(credited(a, "1000.00"))
    deliver(reserved(a, "100.00", uuid.uuid4()))
    deliver(credited(b, "380.00"))  # 120.00 of b's history was lost / b'nin 120.00'lık geçmişi kayıp
    report = system.run()
    assert checks(report)["event_sourced_balances"] == "FAIL"
    with pytest.raises(ValueError):
        es.correct_from_report(report.id, " ")
    plan = es.correct_from_report(report.id, "events lost in the 2026-12-06 incident")
    assert plan == [{"account_id": str(b), "available_delta": "120.00", "reserved_delta": "0.00", "currency": "USD"}]
    assert not AccountEvent.objects.filter(kind="ADJUSTED").exists()  # dry run
    es.correct_from_report(report.id, "events lost in the 2026-12-06 incident", apply=True)
    es.correct_from_report(report.id, "events lost in the 2026-12-06 incident", apply=True)
    fact = AccountEvent.objects.get(kind="ADJUSTED")
    assert (fact.account_id, fact.amount) == (b, Decimal("120.00"))
    assert fact.reason == "events lost in the 2026-12-06 incident"
    assert state(b).state.available == Decimal("500.00")
    assert checks(system.run())["event_sourced_balances"] == "PASS"
