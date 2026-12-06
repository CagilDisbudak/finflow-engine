"""Two real ledger shards: tenant routing, inter-entity transfers, atomic rejection, redelivery, reversal, reports.

İki gerçek defter parçası: kiracı yönlendirme, kişilikler arası transfer, atomik ret, yeniden teslim, ters kayıt."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from finflow_common.auth.principal import Principal
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import PageParams
from finflow_common.messaging.consumer import Outcome

from ledger_service import shards as shard_module
from ledger_service.domain.posting import EntrySpec, LineSpec, PostingRejected
from ledger_service.domain.sharding import intershard_ref, split_entry
from ledger_service.repositories import EntryFilters, LedgerRepository
from ledger_service.services import queries
from ledger_service.services.posting import post_entry
from ledger_service.services.sharded_posting import post_entry_routed, post_reversal_routed
from tests.conftest import alembic_config, create_database, drop_database
from tests.integration.test_consumers import (  # noqa: F401 - processor/chaos_store are fixtures
    account_created,
    chaos_store,
    deliver,
    post_entry_cmd,
    processor,
    replies,
)

SHARD_DB = "test_ledger_s1"
ADMIN = Principal(user_id=uuid.uuid4(), role=Role.ADMIN, email="admin@test")


@pytest.fixture(scope="module")
def shard1_url(migrated_database):
    from alembic import command

    url = create_database(SHARD_DB)
    command.upgrade(alembic_config(url), "head")
    yield url
    drop_database(SHARD_DB)


@pytest.fixture
def two_shards(shard1_url):
    reg = shard_module.configure({1: shard1_url}, {"acme": 1})
    yield reg
    for factory in list(reg.factories.values())[1:]:
        factory.kw["bind"].dispose()
    shard_module._registry = None


@pytest.fixture
def processor_two(two_shards, processor):  # noqa: F811 - the imported fixture
    return processor


def open_account(proc, session_factory, tenant: str | None = None, currency="USD") -> str:
    env = account_created(currency=currency)
    if tenant:
        env = env.model_copy(update={"payload": {**env.payload, "tenant": tenant}})
    assert deliver(proc, env, "account.created") is Outcome.PROCESSED
    return env.payload["account_id"]


def account_in(reg, shard: int, ref: str):
    with reg.factory(shard)() as s:
        return LedgerRepository(s).get_account(ref)


def spec(lines, reference=None, entry_type="TRANSFER", currency="USD") -> EntrySpec:
    return EntrySpec(reference=reference or f"T-{uuid.uuid4()}", entry_type=entry_type, currency=currency,
                     lines=tuple(LineSpec(r, d, Decimal(a)) for r, d, a in lines), payment_id=uuid.uuid4())


def routed(session_factory, s: EntrySpec):
    with session_factory.begin() as session:
        return post_entry_routed(session, s)


def test_accounts_open_in_their_tenants_shard(processor_two, session_factory, two_shards):
    proc, _ = processor_two
    acme = open_account(proc, session_factory, "acme")
    default = open_account(proc, session_factory)
    assert account_in(two_shards, 1, acme) is not None and account_in(two_shards, 0, acme) is None
    assert account_in(two_shards, 0, default) is not None and account_in(two_shards, 1, default) is None
    with session_factory() as s:
        assert two_shards.shard_of(s, acme) == 1 and two_shards.shard_of(s, default) == 0


def test_inter_entity_transfer_is_balanced_in_each_shard_and_mirrored(processor_two, session_factory, two_shards):
    proc, _ = processor_two
    a, c = open_account(proc, session_factory), open_account(proc, session_factory, "acme")
    routed(session_factory, spec([("SYSTEM:CASH:USD", "DEBIT", "100"), (a, "CREDIT", "100")],
                                 entry_type="DEPOSIT"))
    result = routed(session_factory, spec([(a, "DEBIT", "40"), (c, "CREDIT", "40")]))
    assert {ln.account_ref for ln in result.lines} == {a, c, intershard_ref(1, "USD"), intershard_ref(0, "USD")}
    assert account_in(two_shards, 0, a).balance == Decimal("60")
    assert account_in(two_shards, 1, c).balance == Decimal("40")
    with two_shards.read_sessions() as sessions:
        tb = queries.trial_balance(sessions)
    assert tb.all_balanced and all(s.balanced for s in tb.shards)
    pair = next(p for p in tb.intershard if p.currency == "USD")
    assert pair.mirrored and pair.balance + pair.peer_balance == 0


def test_a_rejected_part_posts_nothing_anywhere(processor_two, session_factory, two_shards):
    proc, _ = processor_two
    a, c = open_account(proc, session_factory), open_account(proc, session_factory, "acme")
    s = spec([(a, "DEBIT", "10"), (c, "CREDIT", "10")])  # a has no money → INSUFFICIENT_FUNDS in shard 0
    with pytest.raises(PostingRejected), session_factory.begin() as session:
        post_entry_routed(session, s)
    with two_shards.factory(1)() as s1:
        assert LedgerRepository(s1).get_entry_by_reference(s.reference) is None
    assert account_in(two_shards, 1, c).balance == 0


def test_redelivery_after_the_secondary_shard_committed_completes_the_entry(processor_two, session_factory,
                                                                            two_shards):
    """Crash between the shard-1 commit and the shard-0 commit: the redelivered command replays shard 1.
    Parça 1 commit'i ile parça 0 commit'i arasında çökme: yeniden teslimde parça 1 tekrar edilir."""
    proc, _ = processor_two
    a, c = open_account(proc, session_factory), open_account(proc, session_factory, "acme")
    routed(session_factory, spec([("SYSTEM:CASH:USD", "DEBIT", "50"), (a, "CREDIT", "50")], entry_type="DEPOSIT"))
    s = spec([(a, "DEBIT", "20"), (c, "CREDIT", "20")])
    with session_factory() as s0:
        part1 = split_entry(s, lambda ref: two_shards.shard_of(s0, ref))[1]
    with two_shards.factory(1).begin() as s1:  # only shard 1 made it / yalnızca parça 1 yazıldı
        from ledger_service.services.sharded_posting import _ensure_clearing_accounts

        _ensure_clearing_accounts(s1, part1)
        post_entry(s1, part1)
    result = routed(session_factory, s)  # the redelivery / yeniden teslim
    assert not result.replayed
    assert account_in(two_shards, 0, a).balance == Decimal("30") and account_in(two_shards, 1, c).balance == 20
    again = routed(session_factory, s)
    assert again.replayed


def test_reversal_reverses_every_shards_part(processor_two, session_factory, two_shards):
    proc, _ = processor_two
    a, c = open_account(proc, session_factory), open_account(proc, session_factory, "acme")
    routed(session_factory, spec([("SYSTEM:CASH:USD", "DEBIT", "80"), (a, "CREDIT", "80")], entry_type="DEPOSIT"))
    original = routed(session_factory, spec([(a, "DEBIT", "30"), (c, "CREDIT", "30")]))
    with session_factory.begin() as session:
        rev = post_reversal_routed(session, reference=f"REV-{uuid.uuid4()}", original_reference=original.reference,
                                   payment_id=None, reason="test", correlation_id=None)
    assert len(rev.lines) == 4
    assert account_in(two_shards, 0, a).balance == Decimal("80") and account_in(two_shards, 1, c).balance == 0
    with two_shards.read_sessions() as sessions:
        assert queries.trial_balance(sessions).all_balanced


def test_posting_command_through_the_consumer_replies_with_every_part(processor_two, session_factory, two_shards):
    proc, _ = processor_two
    a, c = open_account(proc, session_factory), open_account(proc, session_factory, "acme")
    deposit = post_entry_cmd(uuid.uuid4(), [("SYSTEM:CASH:USD", "DEBIT", "15.00"), (c, "CREDIT", "15.00")])
    assert deliver(proc, deposit, "ledger.commands") is Outcome.PROCESSED
    assert account_in(two_shards, 1, c).balance == Decimal("15")
    pid = uuid.uuid4()
    cmd = post_entry_cmd(pid, [(c, "DEBIT", "5.00"), (a, "CREDIT", "5.00")], entry_type="TRANSFER")
    assert deliver(proc, cmd, "ledger.commands") is Outcome.PROCESSED
    [reply] = replies(session_factory, cmd)
    assert reply.event_type == "ledger.posted" and len(reply.payload["lines"]) == 4
    with two_shards.read_sessions() as sessions:
        page = queries.list_entries(sessions, ADMIN, EntryFilters(payment_id=pid), PageParams(page=1, page_size=10))
    assert sorted(e.shard for e in page.items) == [0, 1]
    assert {e.reference for e in page.items} == {f"PAY-{pid}"}
