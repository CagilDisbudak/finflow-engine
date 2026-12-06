"""Split one journal entry across ledger shards, keeping every shard balanced (ADR-0015).

Bir yevmiye kaydını defter parçalarına böler; her parça kendi içinde dengede kalır (ADR-0015).

Tenants (legal entities of the banking group) map to ledger shards; a customer account lives in the shard of its
tenant, ``SYSTEM:*`` accounts exist in every shard. For each currency group of the entry:

* all customer lines in one shard → the whole group (system lines included) goes there – the normal case;
* customer lines in several shards (an inter-entity transfer) → system lines go to the *hub* (the shard of the first
  customer line) and every other shard is balanced against the hub through clearing accounts:
  ``SYSTEM:INTERSHARD:<peer>:<CUR>`` on both sides, in opposite directions. Each shard's part is balanced on its own
  (INV-1 per shard) and the two clearing balances mirror each other – the due-to / due-from pair of intercompany
  accounting, checked by reconciliation.

The split is deterministic, so a redelivered command produces the same per-shard parts (idempotent replay).
Bölme belirlenimcidir; yeniden teslim edilen komut aynı parçaları üretir (idempotent).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal

from finflow_common.events.schemas import Direction

from ledger_service.domain.posting import EntrySpec, LineSpec, line_currency

SYSTEM_PREFIX = "SYSTEM:"


def intershard_ref(peer: int, currency: str) -> str:
    return f"SYSTEM:INTERSHARD:{peer}:{currency}"


def is_intershard(account_ref: str) -> bool:
    return account_ref.startswith("SYSTEM:INTERSHARD:")


def split_entry(spec: EntrySpec, shard_of: Callable[[str], int], primary: int = 0) -> dict[int, EntrySpec]:
    """Per-shard entry specs (same reference) whose union carries every original line.

    Parça başına kayıt tanımları (aynı referans); birleşimleri tüm orijinal satırları taşır."""
    customer_shards = {shard_of(line.account_ref) for line in spec.lines
                       if not line.account_ref.startswith(SYSTEM_PREFIX)}
    if len(customer_shards) <= 1:  # the normal case: one shard / olağan durum: tek parça
        return {next(iter(customer_shards), primary): spec}

    groups: dict[str, list[LineSpec]] = {}
    for line in spec.lines:
        groups.setdefault(line_currency(spec.currency, line), []).append(line)
    parts: dict[int, list[LineSpec]] = {}
    for currency, lines in groups.items():
        shards = [shard_of(line.account_ref) for line in lines if not line.account_ref.startswith(SYSTEM_PREFIX)]
        if not shards:  # system-only group (rare) → the shard of the entry's first customer line
            shards = [shard_of(next(line.account_ref for line in spec.lines
                                    if not line.account_ref.startswith(SYSTEM_PREFIX)))]
        hub = shards[0]
        net: dict[int, Decimal] = {}
        for line in lines:
            target = hub if line.account_ref.startswith(SYSTEM_PREFIX) else shard_of(line.account_ref)
            parts.setdefault(target, []).append(line)
            signed = line.amount if line.direction == Direction.DEBIT else -line.amount
            net[target] = net.get(target, Decimal("0")) + signed
        override = currency if currency != spec.currency else None
        for shard, imbalance in sorted(net.items()):
            if shard == hub or imbalance == 0:
                continue
            # The shard owes / is owed the hub: clearing lines on both sides, mirrored.
            # Parça hub'a borçlu / alacaklı: iki tarafta da aynalanan takas satırları.
            out, back = (Direction.CREDIT, Direction.DEBIT) if imbalance > 0 else (Direction.DEBIT, Direction.CREDIT)
            amount = abs(imbalance)
            parts[shard].append(LineSpec(intershard_ref(hub, currency), out, amount, override))
            parts.setdefault(hub, []).append(LineSpec(intershard_ref(shard, currency), back, amount, override))
    return {shard: replace(spec, lines=tuple(lines)) for shard, lines in sorted(parts.items())}
