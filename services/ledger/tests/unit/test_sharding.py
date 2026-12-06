"""Splitting entries across ledger shards (ADR-0015). / Kayıtların defter parçalarına bölünmesi."""

from __future__ import annotations

from decimal import Decimal

from finflow_common.events.schemas import Direction, EntryType

from ledger_service.domain.posting import EntrySpec, LineSpec, line_currency
from ledger_service.domain.sharding import intershard_ref, split_entry

A0, B0, C1, D1 = "acc-a", "acc-b", "acc-c", "acc-d"
SHARD = {A0: 0, B0: 0, C1: 1, D1: 1}
D, C = Direction.DEBIT, Direction.CREDIT


def spec(lines, currency="USD", entry_type=EntryType.TRANSFER):
    return EntrySpec(reference="PAY-1", entry_type=entry_type, currency=currency,
                     lines=tuple(LineSpec(r, d, Decimal(a), cur) for r, d, a, cur in lines))


def balanced(part: EntrySpec) -> bool:
    totals: dict[str, Decimal] = {}
    for line in part.lines:
        cur = line_currency(part.currency, line)
        totals[cur] = totals.get(cur, Decimal(0)) + (line.amount if line.direction == D else -line.amount)
    return all(v == 0 for v in totals.values())


def test_entries_inside_one_shard_are_not_touched():
    s = spec([(C1, D, "10", None), (D1, C, "10", None)])
    assert split_entry(s, SHARD.__getitem__) == {1: s}
    deposit = spec([("SYSTEM:CASH:USD", D, "5", None), (C1, C, "5", None)], entry_type=EntryType.DEPOSIT)
    assert split_entry(deposit, SHARD.__getitem__) == {1: deposit}  # the system line follows the customer


def test_an_inter_entity_transfer_gets_mirrored_clearing_lines():
    parts = split_entry(spec([(A0, D, "25", None), (C1, C, "25", None)]), SHARD.__getitem__)
    assert set(parts) == {0, 1}
    assert [(ln.account_ref, ln.direction, ln.amount) for ln in parts[0].lines] == [
        (A0, D, Decimal("25")), (intershard_ref(1, "USD"), C, Decimal("25"))]
    assert [(ln.account_ref, ln.direction, ln.amount) for ln in parts[1].lines] == [
        (C1, C, Decimal("25")), (intershard_ref(0, "USD"), D, Decimal("25"))]
    assert all(balanced(p) for p in parts.values())
    assert {p.reference for p in parts.values()} == {"PAY-1"}


def test_cross_shard_fx_keeps_each_currency_on_its_side():
    """USD leaves shard 0, EUR arrives in shard 1: no clearing needed, each side balanced in its currency."""
    fx = spec([(A0, D, "100", None), ("SYSTEM:FX:USD", C, "100", None), ("SYSTEM:FX:EUR", D, "92", "EUR"),
               (C1, C, "91.54", "EUR"), ("SYSTEM:FX_REVENUE:EUR", C, "0.46", "EUR")])
    parts = split_entry(fx, SHARD.__getitem__)
    assert {ln.account_ref for ln in parts[0].lines} == {A0, "SYSTEM:FX:USD"}
    assert {ln.account_ref for ln in parts[1].lines} == {C1, "SYSTEM:FX:EUR", "SYSTEM:FX_REVENUE:EUR"}
    assert all(balanced(p) for p in parts.values())


def test_the_split_is_deterministic():
    s = spec([(A0, D, "7", None), (C1, C, "7", None)])
    assert split_entry(s, SHARD.__getitem__) == split_entry(s, SHARD.__getitem__)
