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
