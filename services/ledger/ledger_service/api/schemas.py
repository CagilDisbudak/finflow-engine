"""Pydantic response/request models of the ledger API (docs/api.md §5). Amounts are strings.

Defter API'sinin Pydantic modelleri (docs/api.md §5). Tutarlar metin olarak döner.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from finflow_common.events.schemas import Direction, EntryType
from finflow_common.money import format_amount
from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

#: Output-only Decimal → canonical string (``"200.00"``). Unlike ``MoneyAmount`` it has no upper bound,
#: because aggregates (trial balance, cash account) may legitimately exceed a single-payment maximum.
#: Yalnızca çıktı: Decimal → metin. Toplamlar tek ödeme üst sınırını aşabileceği için sınır yoktur.
Amount = Annotated[Decimal, PlainSerializer(lambda v: format_amount(v), return_type=str, when_used="always")]


class LineOut(BaseModel):
    line_no: int
    account_ref: str
    ledger_account_id: uuid.UUID
    direction: Direction
    amount: Amount
    balance_after: Amount
    currency: str  # per line – cross-currency entries mix currencies / satır para birimi


class EntryOut(BaseModel):
    id: uuid.UUID
    reference: str
    entry_type: EntryType
    payment_id: uuid.UUID | None
    currency: str
    description: str | None
    reverses_entry_id: uuid.UUID | None
    reversed_by_entry_id: uuid.UUID | None
    correlation_id: str | None
    posted_at: datetime
    lines: list[LineOut]
    #: Ledger shard holding this part of the entry (ADR-0015). / Kaydın bu parçasını tutan defter parçası.
    shard: int = 0


class LedgerAccountOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    account_ref: str
    customer_id: uuid.UUID | None
    account_class: str
    normal_side: Direction
    currency: str
    balance: Amount
    allow_negative: bool
    created_at: datetime
    updated_at: datetime


class AccountBalanceOut(BaseModel):
    account_ref: str
    currency: str
    balance: Amount
    total_debits: Amount
    total_credits: Amount
    entry_count: int


class TrialBalanceCurrency(BaseModel):
    currency: str
    total_debits: Amount
    total_credits: Amount
    difference: Amount
    balanced: bool


class ShardTrialBalance(BaseModel):
    shard: int
    balanced: bool
    entry_count: int


class IntershardClearing(BaseModel):
    """Clearing between two shards in one currency: the two balances must mirror (sum to zero).

    İki parça arasındaki takas: iki bakiye birbirini aynalamalı (toplam sıfır)."""

    shard: int
    peer: int
    currency: str
    balance: Amount
    peer_balance: Amount
    mirrored: bool


class TrialBalanceOut(BaseModel):
    currencies: list[TrialBalanceCurrency]
    all_balanced: bool
    entry_count: int
    generated_at: datetime
    shards: list[ShardTrialBalance] = []
    intershard: list[IntershardClearing] = []


class BalanceItem(BaseModel):
    account_ref: str
    customer_id: uuid.UUID | None
    currency: str
    balance: Amount
    computed_balance: Amount
    matches: bool


class BalancesOut(BaseModel):
    items: list[BalanceItem]
    total: int
    mismatched: int


class ReferencesCheckIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    references: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(max_length=10_000)


class ReferencesCheckOut(BaseModel):
    missing: list[str]


class OutboxStatsOut(BaseModel):
    service: str
    pending: int
    failed: int
    published: int
    oldest_pending_age_seconds: float
