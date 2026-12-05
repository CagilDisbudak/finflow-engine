"""Kafka handlers with the real MessageProcessor, InMemoryProducer and PostgreSQL (outbox + inbox).

Gerçek MessageProcessor, InMemoryProducer ve PostgreSQL ile Kafka işleyicileri (outbox + inbox).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from finflow_common.chaos import Chaos
from finflow_common.events import new_event
from finflow_common.events.envelope import EventEnvelope
from finflow_common.messaging.consumer import MessageProcessor, Outcome
from finflow_common.messaging.producer import InMemoryProducer, envelope_message
from finflow_common.outbox.sqlalchemy import OutboxRelay
from sqlalchemy import func, select

from ledger_service.consumers import LedgerConsumers, build_handlers
from ledger_service.db import messaging
from ledger_service.models import JournalEntry, LedgerAccount

ORCH = "orchestrator-service"


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.data.get(key)


@pytest.fixture
def chaos_store() -> FakeRedis:
    return FakeRedis()


@pytest.fixture
def processor(session_factory, chaos_store):
    chaos = Chaos("ledger", client=chaos_store, ttl_cache=0)
    consumers = LedgerConsumers(session_factory, chaos=chaos, unknown_account_max_attempts=3)
    producer = InMemoryProducer()
    proc = MessageProcessor(service="ledger-service", group_id="ledger-service", handlers=consumers.handlers(),
                            producer=producer, max_retries=5)
    return proc, producer


def deliver(proc: MessageProcessor, env: EventEnvelope, topic: str, attempt: int | None = None) -> Outcome:
    msg = envelope_message(topic, env)
    if attempt is None:
        return proc.process(msg.topic, msg.key, msg.value, msg.headers)
    headers = [*msg.headers, ("x-original-topic", topic.encode()), ("x-attempt", str(attempt).encode())]
    return proc.process("retry.ledger-service", msg.key, msg.value, headers)


def replies(session_factory, command: EventEnvelope) -> list[EventEnvelope]:
    """Outbox rows caused by a command, in insertion order. / Bir komutun outbox'a yazdığı yanıtlar."""
    model = messaging.OutboxMessage
    with session_factory() as s:
        rows = s.execute(select(model).where(model.payload["causation_id"].as_string() == str(command.event_id))
                         .order_by(model.id)).scalars().all()
        for row in rows:
            assert row.topic == row.event_type and row.message_key == command.payload["payment_id"]
        return [EventEnvelope.model_validate(r.payload) for r in rows]


def account_created(account_id=None, customer_id=None, currency="USD", overdraft="0.00") -> EventEnvelope:
    account_id = account_id or uuid.uuid4()
    return new_event("account.created", {
        "account_id": account_id, "customer_id": customer_id or uuid.uuid4(), "account_number": "FF00 1234",
        "account_type": "CHECKING", "currency": currency, "overdraft_limit": overdraft,
        "created_at": datetime.now(UTC)}, producer="account-service", key=str(account_id))


def post_entry_cmd(payment_id, lines, *, reference=None, entry_type="DEPOSIT", currency="USD", saga_id=None):
    return new_event("ledger.post_entry", {
        "saga_id": saga_id or uuid.uuid4(), "payment_id": payment_id, "step": "POST_LEDGER",
        "reference": reference or f"PAY-{payment_id}", "entry_type": entry_type, "currency": currency,
        "description": "test", "lines": [{"account_ref": r, "direction": d, "amount": a} for r, d, a in lines],
    }, producer=ORCH, key=str(payment_id), correlation_id=f"corr-{payment_id}")


def reversal_cmd(payment_id, original_reference, reference=None):
    return new_event("ledger.post_reversal", {
        "saga_id": uuid.uuid4(), "payment_id": payment_id, "step": "POST_REVERSAL",
        "reference": reference or f"REV-{payment_id}", "original_reference": original_reference, "reason": "test",
    }, producer=ORCH, key=str(payment_id), correlation_id=f"corr-{payment_id}")


def open_via_event(proc, session_factory, **kw) -> str:
    env = account_created(**kw)
    assert deliver(proc, env, "account.created") is Outcome.PROCESSED
    return env.payload["account_id"]


# ------------------------------------------------------------------------------- account.created
def test_account_created_opens_ledger_account_idempotently(processor, session_factory):
    proc, _ = processor
    env = account_created(currency="EUR", overdraft="100.00")
    assert deliver(proc, env, "account.created") is Outcome.PROCESSED
    assert deliver(proc, env, "account.created") is Outcome.PROCESSED  # duplicate delivery
    redelivered = account_created(account_id=uuid.UUID(env.payload["account_id"]),
                                  customer_id=uuid.UUID(env.payload["customer_id"]), currency="EUR")
    assert deliver(proc, redelivered, "account.created") is Outcome.PROCESSED  # new event id, same account
    with session_factory() as s:
        rows = s.execute(select(LedgerAccount).where(LedgerAccount.account_ref == env.payload["account_id"])).all()
        assert len(rows) == 1
        acc = rows[0][0]
        assert (acc.account_class, acc.normal_side, acc.currency, acc.allow_negative, str(acc.customer_id)) == (
            "LIABILITY", "CREDIT", "EUR", True, env.payload["customer_id"])


def test_account_created_without_overdraft_is_non_negative(processor, session_factory):
    proc, _ = processor
    ref = open_via_event(proc, session_factory)
    with session_factory() as s:
        assert s.execute(select(LedgerAccount.allow_negative).where(LedgerAccount.account_ref == ref)).scalar_one() \
            is False


# ----------------------------------------------------------------------------- ledger.post_entry
def test_post_entry_writes_posted_reply_to_outbox(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "120.00"), (acct, "CREDIT", "120.00")])
    assert deliver(proc, cmd, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, cmd)
    assert reply.event_type == "ledger.posted" and reply.producer == "ledger-service"
    assert reply.key == str(pid) and reply.correlation_id == cmd.correlation_id
    assert reply.causation_id == str(cmd.event_id)
    p = reply.payload
    assert (p["saga_id"], p["payment_id"], p["step"]) == (cmd.payload["saga_id"], str(pid), "POST_LEDGER")
    assert p["reference"] == f"PAY-{pid}" and p["entry_type"] == "DEPOSIT" and p["currency"] == "USD"
    assert p["reverses_reference"] is None
    cust = next(line for line in p["lines"] if line["account_ref"] == acct)
    assert cust["direction"] == "CREDIT" and cust["amount"] == "120.00" and cust["balance_after"] == "120.00"
    assert cust["customer_id"] is not None
    with session_factory() as s:
        entry = s.execute(select(JournalEntry).where(JournalEntry.reference == f"PAY-{pid}")).scalar_one()
        assert entry.correlation_id == cmd.correlation_id and entry.payment_id == pid


def test_duplicate_command_event_is_applied_once(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "10.00"), (acct, "CREDIT", "10.00")])
    for _ in range(3):
        assert deliver(proc, cmd, "ledger.commands") is Outcome.PROCESSED
    assert len(replies(session_factory, cmd)) == 1  # inbox skipped the duplicates
    with session_factory() as s:
        assert s.execute(select(func.count()).select_from(JournalEntry).where(
            JournalEntry.reference == f"PAY-{pid}")).scalar_one() == 1
        assert s.execute(select(LedgerAccount.balance).where(LedgerAccount.account_ref == acct)).scalar_one() == \
            Decimal("10.00")


def test_resent_command_with_new_event_id_re_emits_original_outcome(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid, saga = uuid.uuid4(), uuid.uuid4()
    lines = [("SYSTEM:CASH:USD", "DEBIT", "7.00"), (acct, "CREDIT", "7.00")]
    first = post_entry_cmd(pid, lines, saga_id=saga)
    resent = post_entry_cmd(pid, lines, saga_id=saga)  # orchestrator timeout → identical payload, new id
    assert first.event_id != resent.event_id
    deliver(proc, first, "ledger.commands")
    deliver(proc, resent, "ledger.commands")
    [r1], [r2] = replies(session_factory, first), replies(session_factory, resent)
    assert r1.event_type == r2.event_type == "ledger.posted"
    assert r1.payload["entry_id"] == r2.payload["entry_id"]
    assert r1.payload["lines"] == r2.payload["lines"]
    with session_factory() as s:
        assert s.execute(select(LedgerAccount.balance).where(LedgerAccount.account_ref == acct)).scalar_one() == \
            Decimal("7.00")


def test_reference_conflict_reply(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    deliver(proc, post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "5.00"), (acct, "CREDIT", "5.00")]),
            "ledger.commands")
    other = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "6.00"), (acct, "CREDIT", "6.00")])
    assert deliver(proc, other, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, other)
    assert reply.event_type == "ledger.posting_failed"
    assert reply.payload["reason_code"] == "REFERENCE_CONFLICT" and reply.payload["reference"] == f"PAY-{pid}"
    assert reply.payload["step"] == "POST_LEDGER" and reply.causation_id == str(other.event_id)


def test_insufficient_funds_reply(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [(acct, "DEBIT", "1.00"), ("SYSTEM:CASH:USD", "CREDIT", "1.00")],
                         entry_type="WITHDRAWAL")
    assert deliver(proc, cmd, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, cmd)
    assert (reply.event_type, reply.payload["reason_code"]) == ("ledger.posting_failed", "INSUFFICIENT_FUNDS")


def test_unbalanced_and_malformed_commands_get_failure_replies(processor, session_factory):
    proc, producer = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    unbalanced = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "5.00"), (acct, "CREDIT", "4.00")])
    assert deliver(proc, unbalanced, "ledger.commands") is Outcome.PROCESSED
    assert replies(session_factory, unbalanced)[0].payload["reason_code"] == "UNBALANCED_ENTRY"

    # A single line violates the command schema (min 2 lines): still answered so the saga does not hang.
    pid2 = uuid.uuid4()
    raw = EventEnvelope(event_type="ledger.post_entry", correlation_id="corr-malformed", producer=ORCH, key=str(pid2),
                        payload={"saga_id": str(uuid.uuid4()), "payment_id": str(pid2), "step": "POST_LEDGER",
                                 "reference": f"PAY-{pid2}", "entry_type": "DEPOSIT", "currency": "USD",
                                 "lines": [{"account_ref": acct, "direction": "CREDIT", "amount": "1.00"}]})
    assert deliver(proc, raw, "ledger.commands") is Outcome.PROCESSED
    assert deliver(proc, raw, "ledger.commands") is Outcome.PROCESSED  # duplicate → no second reply
    [reply] = replies(session_factory, raw)
    assert reply.payload["reason_code"] == "INVALID_ENTRY" and "lines" in reply.payload["reason"]

    # Not even addressable (no saga fields) → dead letter. / Adreslenemeyen komut → DLQ.
    garbage = EventEnvelope(event_type="ledger.post_entry", correlation_id="corr-garbage", producer=ORCH, key="x",
                            payload={"hello": "world"})
    assert deliver(proc, garbage, "ledger.commands") is Outcome.DEAD_LETTERED
    assert producer.messages[-1].topic == "dlq.ledger-service"


def test_unknown_account_retries_then_fails(processor, session_factory):
    """account.created may arrive after the command: retry while attempt < 3, then UNKNOWN_ACCOUNT."""
    proc, producer = processor
    ghost = str(uuid.uuid4())
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "3.00"), (ghost, "CREDIT", "3.00")])
    for attempt in (None, 1, 2):
        assert deliver(proc, cmd, "ledger.commands", attempt=attempt) is Outcome.RETRIED
        assert producer.messages[-1].topic == "retry.ledger-service"
    assert replies(session_factory, cmd) == []  # transaction (incl. inbox claim) rolled back
    assert deliver(proc, cmd, "ledger.commands", attempt=3) is Outcome.PROCESSED
    [reply] = replies(session_factory, cmd)
    assert reply.payload["reason_code"] == "UNKNOWN_ACCOUNT" and ghost in reply.payload["reason"]


def test_unknown_account_recovers_when_account_arrives(processor, session_factory):
    proc, _ = processor
    account_id = uuid.uuid4()
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "3.00"), (str(account_id), "CREDIT", "3.00")])
    assert deliver(proc, cmd, "ledger.commands") is Outcome.RETRIED
    assert deliver(proc, account_created(account_id=account_id), "account.created") is Outcome.PROCESSED
    assert deliver(proc, cmd, "ledger.commands", attempt=1) is Outcome.PROCESSED
    assert replies(session_factory, cmd)[0].event_type == "ledger.posted"


def test_chaos_unavailable_makes_handlers_retry(processor, session_factory, chaos_store):
    proc, producer = processor
    chaos_store.data["chaos:ledger:unavailable"] = "1"
    env = account_created()
    assert deliver(proc, env, "account.created") is Outcome.RETRIED
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "1.00"), (str(uuid.uuid4()), "CREDIT", "1.00")])
    assert deliver(proc, cmd, "ledger.commands") is Outcome.RETRIED
    assert "unavailable" in dict(producer.messages[-1].headers)["x-error"].decode()
    del chaos_store.data["chaos:ledger:unavailable"]
    assert deliver(proc, env, "account.created") is Outcome.PROCESSED


# --------------------------------------------------------------------------- ledger.post_reversal
def test_reversal_command_flow_and_idempotency(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    deliver(proc, post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "50.00"), (acct, "CREDIT", "50.00")]),
            "ledger.commands")
    rev = reversal_cmd(pid, f"PAY-{pid}")
    assert deliver(proc, rev, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, rev)
    assert reply.event_type == "ledger.posted"
    p = reply.payload
    assert (p["entry_type"], p["reference"], p["reverses_reference"], p["step"]) == (
        "REVERSAL", f"REV-{pid}", f"PAY-{pid}", "POST_REVERSAL")
    cust = next(line for line in p["lines"] if line["account_ref"] == acct)
    assert cust["direction"] == "DEBIT" and cust["balance_after"] == "0.00"

    again = reversal_cmd(pid, f"PAY-{pid}")  # re-sent with a new event id
    assert deliver(proc, again, "ledger.commands") is Outcome.PROCESSED
    [reply2] = replies(session_factory, again)
    assert reply2.payload["entry_id"] == p["entry_id"]
    with session_factory() as s:
        assert s.execute(select(LedgerAccount.balance).where(LedgerAccount.account_ref == acct)).scalar_one() == 0


def test_reversal_original_not_found_reply(processor, session_factory):
    proc, _ = processor
    pid = uuid.uuid4()
    rev = reversal_cmd(pid, f"PAY-{pid}")
    assert deliver(proc, rev, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, rev)
    assert (reply.event_type, reply.payload["reason_code"]) == ("ledger.posting_failed", "ORIGINAL_NOT_FOUND")


def test_malformed_reversal_gets_invalid_entry(processor, session_factory):
    proc, _ = processor
    pid = uuid.uuid4()
    raw = EventEnvelope(event_type="ledger.post_reversal", correlation_id="corr-bad-rev", producer=ORCH,
                        key=str(pid), payload={"saga_id": str(uuid.uuid4()), "payment_id": str(pid),
                                               "step": "POST_REVERSAL", "reference": f"REV-{pid}"})
    assert deliver(proc, raw, "ledger.commands") is Outcome.PROCESSED
    assert replies(session_factory, raw)[0].payload["reason_code"] == "INVALID_ENTRY"


# --------------------------------------------------------------------------------- outbox relay
def test_outbox_relay_publishes_replies_keyed_by_payment(processor, session_factory):
    proc, _ = processor
    acct = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [("SYSTEM:CASH:USD", "DEBIT", "2.00"), (acct, "CREDIT", "2.00")])
    deliver(proc, cmd, "ledger.commands")
    kafka = InMemoryProducer()
    relay = OutboxRelay(session_factory, messaging, kafka)
    while relay.run_once():
        pass
    published = [m for m in kafka.messages if EventEnvelope.from_bytes(m.value).causation_id == str(cmd.event_id)]
    assert len(published) == 1
    assert published[0].topic == "ledger.posted" and published[0].key == str(pid)
    with session_factory() as s:
        stats = messaging.stats(s)
    assert stats["pending"] == 0 and stats["published"] >= 1


def test_build_handlers_uses_service_session(session_factory):
    handlers = build_handlers(chaos=Chaos("ledger", client=FakeRedis()))
    assert set(handlers) == {"account.created", "ledger.post_entry", "ledger.post_reversal"}


def test_unique_reference_race_on_disjoint_accounts_is_retried(processor, session_factory, ledger):
    """Two different entries with the same reference on disjoint accounts: the loser hits UNIQUE(reference)
    while the winner is still uncommitted → retryable; on redelivery it answers REFERENCE_CONFLICT.

    Aynı referanslı iki farklı kayıt: kaybeden UNIQUE(reference) ihlaline düşer → yeniden denenir.
    """
    import threading
    import time

    from sqlalchemy import text

    from ledger_service.domain.posting import EntrySpec, LineSpec
    from ledger_service.services.posting import post_entry

    proc, _ = processor
    a = open_via_event(proc, session_factory)
    b = open_via_event(proc, session_factory)
    pid = uuid.uuid4()
    reference = f"PAY-{pid}"
    c, _ = ledger.open_account(overdraft=Decimal("10"))
    d, _ = ledger.open_account()
    winner = session_factory()
    winner.begin()
    post_entry(winner, EntrySpec(reference=reference, entry_type="TRANSFER", currency="USD", payment_id=pid,
                                 lines=(LineSpec(c, "DEBIT", Decimal("1.00")), LineSpec(d, "CREDIT", Decimal("1.00")))))
    loser = post_entry_cmd(pid, [(a, "DEBIT", "0.01"), (b, "CREDIT", "0.01")], entry_type="TRANSFER")
    ledger.deposit(a, "1.00")
    outcome: list[Outcome] = []
    t = threading.Thread(target=lambda: outcome.append(deliver(proc, loser, "ledger.commands")))
    t.start()
    try:
        deadline = time.monotonic() + 10
        with session_factory() as s:  # wait until the loser blocks on the unique index / kilit beklenir
            while time.monotonic() < deadline:
                waiting = s.execute(text("SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                                         "AND datname = current_database()")).scalar_one()
                s.rollback()
                if waiting:
                    break
                time.sleep(0.02)
            assert waiting, "loser never blocked on the reference index"
    finally:
        winner.commit()
        winner.close()
    t.join(timeout=10)
    assert outcome == [Outcome.RETRIED]
    assert replies(session_factory, loser) == []
    assert deliver(proc, loser, "ledger.commands", attempt=1) is Outcome.PROCESSED
    [reply] = replies(session_factory, loser)
    assert reply.payload["reason_code"] == "REFERENCE_CONFLICT"
    assert ledger.balance(a) == Decimal("1.00")
