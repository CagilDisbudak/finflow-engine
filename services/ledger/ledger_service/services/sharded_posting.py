"""Posting across ledger shards (ADR-0015). / Defter parçaları arasında kayıt.

``post_entry_routed`` / ``post_reversal_routed`` are what the command handlers call. With one shard, or when every
customer line of an entry lives in shard 0, they are exactly ``post_entry`` / ``post_reversal`` in the caller's
transaction. Otherwise:

1. the entry is split per shard (``domain.sharding.split_entry``) – each part balanced, clearing lines mirrored;
2. every part is posted in its shard's own transaction – secondary shards in ascending order, shard 0 last, so all
   postings take cross-shard locks in the same order (no deadlock cycle) – and nothing is committed yet. A rejected
   part (insufficient funds, unknown account …) rolls every part back;
3. the secondary shards commit, then the caller commits shard 0 together with the inbox record and the reply.

If the process dies between 3a and 3b, the command is redelivered (its offset was not committed): the secondary
parts replay (same reference, same content → idempotent) and shard 0 is posted then. Reconciliation verifies that
clearing balances mirror each other across shards, so a half-posted entry could not go unnoticed.

1. Kayıt parçalara bölünür (her parça dengeli). 2. Her parça kendi parçasının işleminde yazılır (ikincil parçalar
artan sırada, parça 0 en son; henüz commit yok); reddedilen parça hepsini geri alır. 3. İkincil parçalar commit
edilir, sonra çağıran parça 0'ı inbox ve yanıtla birlikte commit eder. Arada çökme olursa komut yeniden teslim
edilir; ikincil parçalar idempotent biçimde tekrar edilir.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal

from finflow_common.events.schemas import Direction
from sqlalchemy.orm import Session

from ledger_service.domain.posting import AccountClass, EntrySpec, line_currency
from ledger_service.domain.sharding import is_intershard, split_entry
from ledger_service.repositories import LedgerRepository
from ledger_service.services.posting import PostedLineView, PostingResult, post_entry, post_reversal
from ledger_service.shards import registry


def _ensure_clearing_accounts(session: Session, spec: EntrySpec) -> None:
    repo = LedgerRepository(session)
    for line in spec.lines:
        if is_intershard(line.account_ref):
            repo.create_account_if_absent(
                account_ref=line.account_ref, customer_id=None, account_class=AccountClass.ASSET.value,
                normal_side=Direction.DEBIT.value, currency=line_currency(spec.currency, line), allow_negative=True,
                balance=Decimal("0"), version=0,
            )


def _merge(results: list[tuple[int, PostingResult]]) -> PostingResult:
    """One result for the reply: lines of every part, renumbered. / Yanıt için tek sonuç."""
    ordered = sorted(results, key=lambda r: r[0])
    primary = ordered[0][1]
    lines: list[PostedLineView] = []
    for _shard, result in ordered:
        lines.extend(result.lines)
    return replace(primary, lines=tuple(replace(line, line_no=i) for i, line in enumerate(lines, start=1)),
                   posted_at=max(r.posted_at for _s, r in ordered), replayed=all(r.replayed for _s, r in ordered))


def _post_parts(primary_session: Session, shards: list[int],
                operation: Callable[[Session, int], PostingResult]) -> PostingResult:
    reg = registry()
    secondary: dict[int, Session] = {}
    results: list[tuple[int, PostingResult]] = []
    try:
        for shard in sorted(s for s in shards if s != 0):  # ascending, shard 0 last / artan sıra, 0 en son
            session = reg.factory(shard)()
            secondary[shard] = session
            session.begin()
            results.append((shard, operation(session, shard)))
        if 0 in shards:
            results.append((0, operation(primary_session, 0)))
        for session in secondary.values():
            session.commit()
    except BaseException:
        for session in secondary.values():
            session.rollback()
        raise
    finally:
        for session in secondary.values():
            session.close()
    return _merge(results)


def post_entry_routed(primary_session: Session, spec: EntrySpec) -> PostingResult:
    reg = registry()
    if not reg.sharded:
        return post_entry(primary_session, spec)
    parts = split_entry(spec, lambda ref: reg.shard_of(primary_session, ref))
    if list(parts) == [0]:
        return post_entry(primary_session, spec)

    def operation(session: Session, shard: int) -> PostingResult:
        _ensure_clearing_accounts(session, parts[shard])
        return post_entry(session, parts[shard])

    return _post_parts(primary_session, list(parts), operation)


def post_reversal_routed(primary_session: Session, **kwargs: object) -> PostingResult:
    """Reverse every shard's part of the original (same reversal reference in each). / Her parçayı ters çevirir."""
    reg = registry()
    if not reg.sharded:
        return post_reversal(primary_session, **kwargs)  # type: ignore[arg-type]
    original = str(kwargs["original_reference"])
    shards = [0] if LedgerRepository(primary_session).get_entry_by_reference(original) else []
    for shard in reg.ids:
        if shard == 0:
            continue
        with reg.factory(shard)() as session:
            if LedgerRepository(session).get_entry_by_reference(original) is not None:
                shards.append(shard)
    if shards in ([], [0]):
        return post_reversal(primary_session, **kwargs)  # type: ignore[arg-type]
    return _post_parts(primary_session, shards,
                       lambda session, _shard: post_reversal(session, **kwargs))  # type: ignore[arg-type]
