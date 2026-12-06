"""Outbox relay + inbox against real PostgreSQL. / Gerçek PostgreSQL üzerinde outbox relay + inbox."""

import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from finflow_common.events import new_event
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.sqlalchemy import Messaging, OutboxRelay


class Base(DeclarativeBase):
    pass


messaging = Messaging(Base, "test-service")


@pytest.fixture()
def session_factory(pg_url):
    engine = create_engine(pg_url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(engine, expire_on_commit=False)
    engine.dispose()


def _event(i=0):
    return new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                     producer="identity-service", key=f"k{i}")


def test_relay_publishes_in_order_and_marks_published(session_factory):
    with session_factory() as s, s.begin():
        for i in range(5):
            messaging.add(s, _event(i))
    producer = InMemoryProducer()
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.run_once() == 5
    assert [m.key for m in producer.messages] == [f"k{i}" for i in range(5)]
    assert relay.run_once() == 0
    with session_factory() as s:
        assert messaging.stats(s)["published"] == 5


def test_relay_retries_after_broker_outage(session_factory):
    with session_factory() as s, s.begin():
        messaging.add(s, _event())
    producer = InMemoryProducer()
    producer.fail = True
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.run_once() == 0
    with session_factory() as s:
        row = s.execute(select(messaging.OutboxMessage)).scalar_one()
        assert row.status == "PENDING" and row.attempts == 1 and "outage" in row.last_error
        row.available_at = func.now() - timedelta(seconds=1)  # skip the backoff wait for the test
        s.commit()
    producer.fail = False
    assert relay.run_once() == 1


def test_rollback_discards_outbox_row(session_factory):
    """Business change and event commit or roll back together. / İş değişikliği ve olay birlikte geri alınır."""
    with pytest.raises(RuntimeError), session_factory() as s, s.begin():
        messaging.add(s, _event())
        raise RuntimeError("business failure")
    with session_factory() as s:
        assert messaging.stats(s)["pending"] == 0


def test_inbox_claims_once_even_concurrently(session_factory):
    env = _event()
    results = []
    barrier = threading.Barrier(8)

    def worker():
        barrier.wait()
        with session_factory() as s, s.begin():
            results.append(messaging.claim(s, "consumer-a", env))

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count(True) == 1
    with session_factory() as s, s.begin():
        assert messaging.claim(s, "consumer-b", env) is True  # different consumer group


def test_only_one_relay_publishes_at_a_time(session_factory):
    """With several worker replicas, a second relay skips the round while the first holds the advisory lock.

    Birden çok worker kopyasında ikinci relay, ilki kilidi tutarken turu atlar (yayın sırası korunur).
    """
    from finflow_common.outbox.locking import relay_lock_key

    with session_factory() as s, s.begin():
        for i in range(3):
            messaging.add(s, _event(i))
    producer = InMemoryProducer()
    relay = OutboxRelay(session_factory, messaging, producer)
    with session_factory() as holder, holder.begin():
        # Simulate another replica in the middle of a batch. / Parti ortasındaki başka bir kopyayı taklit et.
        assert holder.execute(select(func.pg_try_advisory_xact_lock(relay_lock_key("test-service")))).scalar()
        assert relay.run_once() == 0
        assert producer.messages == []
    assert relay.run_once() == 3  # lock released at commit → this replica takes over at once
    assert [m.key for m in producer.messages] == ["k0", "k1", "k2"]


def test_concurrent_relays_keep_per_key_order(session_factory):
    """Two relays racing over many small batches still publish every event exactly once and in id order."""
    with session_factory() as s, s.begin():
        for i in range(60):
            messaging.add(s, _event(i % 3))
    import random
    import time

    class SlowBroker(InMemoryProducer):
        """Random broker latency so that two in-flight batches really overlap. / Partilerin çakışması için gecikme."""

        def publish_batch(self, messages, timeout=15.0):
            time.sleep(random.uniform(0, 0.01))
            return super().publish_batch(messages, timeout)

    producer = SlowBroker()
    relays = [OutboxRelay(session_factory, messaging, producer, batch_size=4) for _ in range(2)]
    barrier = threading.Barrier(2)

    def drain(relay):
        barrier.wait()
        idle = 0
        while idle < 20:
            idle = 0 if relay.run_once() else idle + 1

    threads = [threading.Thread(target=drain, args=(r,)) for r in relays]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(producer.messages) == 60
    for key in ("k0", "k1", "k2"):
        refs = [m.ref for m in producer.messages if m.key == key]
        assert refs == sorted(refs)  # outbox ids of one key are published in commit order


def test_relay_lock_key_is_stable_and_per_service():
    from finflow_common.outbox.locking import relay_lock_key

    assert relay_lock_key("payment-service") == relay_lock_key("payment-service")
    assert relay_lock_key("payment-service") != relay_lock_key("orchestrator-service")
    assert -(2**63) <= relay_lock_key("x") < 2**63


def test_relay_backs_off_while_the_broker_is_unreachable(session_factory):
    """A replica that cannot publish retries 1-2 times in 3 s instead of ~12 times (it would hog the relay lock)."""
    with session_factory() as s, s.begin():
        for i in range(50):  # fresh rows keep becoming due, so only the relay's own backoff limits the rounds
            messaging.add(s, _event(i))
    attempts = []

    class DeadBroker(InMemoryProducer):
        def publish_batch(self, messages, timeout=15.0):
            attempts.append(len(messages))
            return [ConnectionError("broker unreachable") for _ in messages]

    relay = OutboxRelay(session_factory, messaging, DeadBroker(), batch_size=5)
    stop = threading.Event()
    t = threading.Thread(target=relay.run_forever, args=(stop, 0.25))
    t.start()
    stop.wait(3)
    stop.set()
    t.join(5)
    assert 1 <= len(attempts) <= 2


def test_later_event_of_a_key_waits_while_an_earlier_one_backs_off(session_factory):
    """After a broker hiccup the earlier event of a payment is in retry backoff: its later events must wait,
    other keys keep flowing. / Önceki olay geri çekilmedeyken aynı anahtarın sonraki olayları bekler."""
    with session_factory() as s, s.begin():
        messaging.add(s, _event(1))  # k1 – first event, will be in backoff
        messaging.add(s, _event(1))  # k1 – second event, must not overtake
        messaging.add(s, _event(2))  # k2 – unrelated key
    with session_factory() as s, s.begin():
        first = s.execute(select(messaging.OutboxMessage).order_by(messaging.OutboxMessage.id)).scalars().first()
        first.attempts = 1
        first.available_at = func.now() + timedelta(minutes=5)
    producer = InMemoryProducer()
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.run_once() == 1
    assert [m.key for m in producer.messages] == ["k2"]
    with session_factory() as s, s.begin():
        s.get(messaging.OutboxMessage, first.id).available_at = func.now() - timedelta(seconds=1)
    assert relay.run_once() == 2
    assert [m.key for m in producer.messages] == ["k2", "k1", "k1"]
    assert [m.ref for m in producer.messages[1:]] == sorted(m.ref for m in producer.messages[1:])


def test_operator_discard_and_requeue_only_touch_failed_rows(session_factory):
    """Superseded FAILED rows can be discarded (dry run by default) and stop counting as failed.

    Gereksiz hale gelmiş FAILED satırlar atılabilir (varsayılan önizleme) ve artık hata sayılmaz."""
    from finflow_common.outbox import admin

    with session_factory() as s, s.begin():
        for i in range(4):
            messaging.add(s, _event(i))
    with session_factory() as s, s.begin():
        rows = s.execute(select(messaging.OutboxMessage).order_by(messaging.OutboxMessage.id)).scalars().all()
        for r in rows[:3]:
            r.status, r.attempts, r.last_error = "FAILED", 20, "Local: Message timed out"
        ids = [r.id for r in rows]
    engine = session_factory.kw["bind"]

    assert [r["id"] for r in admin.list_failed(engine)] == ids[:3]
    assert admin.discard_failed(engine, "superseded by resends", ids=ids[:2]) == ids[:2]  # dry run
    with session_factory() as s:
        assert messaging.stats(s)["failed"] == 3
    with pytest.raises(ValueError):
        admin.discard_failed(engine, "  ", apply=True)

    assert admin.discard_failed(engine, "superseded by resends", ids=ids[:2] + [ids[3]], apply=True) == ids[:2]
    assert admin.requeue_failed_rows(engine, apply=True) == [ids[2]]
    with session_factory() as s:
        stats = messaging.stats(s)
        assert stats["failed"] == 0 and stats["discarded"] == 2 and stats["pending"] == 2
        first = s.get(messaging.OutboxMessage, ids[0])
        assert first.status == "DISCARDED" and first.last_error.startswith("discarded by operator: superseded")


def test_aborted_transaction_backs_off_only_the_poison_row(session_factory):
    """One poison message aborts the relay's Kafka transaction: only its row counts an attempt and backs off; the
    collateral rows are published in the next round – except later rows of the poison key (per-key order).
    Zehirli mesaj transaction'ı iptal eder: yalnızca onun satırı geri çekilir; diğerleri sonraki turda yayımlanır
    (zehirli anahtarın sonraki satırları hariç – anahtar bazlı sıra)."""
    with session_factory() as s, s.begin():
        messaging.add(s, _event(1))
        messaging.add(s, _event(9))  # poison
        messaging.add(s, _event(2))
        messaging.add(s, _event(9))  # later event of the poison key
    with session_factory() as s:
        ids = s.execute(select(messaging.OutboxMessage.id).order_by(messaging.OutboxMessage.id)).scalars().all()
    producer = InMemoryProducer(transactional=True)
    producer.poison_refs = {ids[1]}  # only the first k9 event is broken
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.run_once() == 0
    assert producer.messages == []  # nothing of the aborted transaction is visible
    with session_factory() as s:
        rows = s.execute(select(messaging.OutboxMessage).order_by(messaging.OutboxMessage.id)).scalars().all()
        assert [r.attempts for r in rows] == [0, 1, 0, 0]
        assert rows[1].last_error == "poison message"
    assert relay.run_once() == 2
    assert [m.key for m in producer.messages] == ["k1", "k2"]
    with session_factory() as s:
        assert [r.status for r in s.execute(select(messaging.OutboxMessage).order_by(messaging.OutboxMessage.id))
                .scalars()] == ["PUBLISHED", "PENDING", "PUBLISHED", "PENDING"]


def test_failed_transaction_without_a_culprit_backs_off_every_row(session_factory):
    """Commit timeout / broker gone: no message is to blame, so every row counts the attempt."""
    with session_factory() as s, s.begin():
        for i in range(3):
            messaging.add(s, _event(i))
    producer = InMemoryProducer(transactional=True)
    producer.fail = True
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.run_once() == 0
    with session_factory() as s:
        assert [r.attempts for r in s.execute(select(messaging.OutboxMessage)).scalars()] == [1, 1, 1]


def test_cdc_mode_relay_never_publishes(session_factory, monkeypatch):
    """OUTBOX_PUBLISHER=cdc: the relay publishes nothing; without a replication slot no row is marked published.
    CDC modunda relay hiçbir şey yayımlamaz; replikasyon slotu yoksa hiçbir satır yayımlandı sayılmaz."""
    monkeypatch.setenv("OUTBOX_PUBLISHER", "cdc")
    with session_factory() as s, s.begin():
        messaging.add(s, _event(1))
    producer = InMemoryProducer()
    relay = OutboxRelay(session_factory, messaging, producer)
    assert relay.cdc is not None
    assert relay.run_once() == 0
    assert producer.messages == []
    with session_factory() as s:
        assert messaging.stats(s)["pending"] == 1
