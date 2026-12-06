"""Event-sourced account read model with snapshots (ADR-0010).

Anlık görüntülü, olay kaynaklı hesap okuma modeli (ADR-0010).

* **Stream.** Integration events (``account.*``, ``funds.*``) are translated into account-level facts and appended
  to ``account_events`` with a gapless per-account ``seq``. The stream head is locked while appending, so two
  workers never reuse a number. A fact is identified by its business operation, not by the event id: a saga
  re-sends a timed-out command with a new event id and the (idempotent) account service answers again with a new
  event id – counting that reply twice would double the movement (found by the reconciliation check).
* **Fold.** The state is never stored as "the truth": it is the fold of the stream. Balance amounts are sums, so
  the result does not depend on the order in which Kafka delivered the events of different topics; the status is
  last-writer-wins by event time.
* **Snapshots.** Every ``SNAPSHOT_EVERY`` events the folded state is stored. The current state = latest snapshot
  + the events after it (at most ``SNAPSHOT_EVERY - 1``).
* **Time travel.** ``state_at(account, t)`` uses the latest snapshot whose events all happened before ``t`` and
  replays later events with ``occurred_at <= t``.
* The account service stays the source of truth; reconciliation compares the fold with its balances.

* **Akış.** Entegrasyon olayları hesap düzeyindeki olgulara çevrilir ve hesap başına boşluksuz ``seq`` ile
  ``account_events``'e eklenir; ekleme sırasında akış başı kilitlenir, aynı olay iki kez eklenmez.
* **Katlama.** Durum, akışın katlanmasıdır; tutarlar toplam olduğundan sonuç olayların geliş sırasına bağlı değildir.
* **Anlık görüntü.** Her ``SNAPSHOT_EVERY`` olayda durum saklanır; güncel durum = son anlık görüntü + sonrası.
* **Zamanda yolculuk.** ``state_at(hesap, t)`` t anındaki durumu verir.
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from django.db import transaction
from django.db.models import Max
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import (
    AccountCreated,
    AccountStatusChanged,
    FundsCaptured,
    FundsCredited,
    FundsReleased,
    FundsReserved,
)
from finflow_common.logging import get_logger

from projections.models import AccountEvent, AccountSnapshot, AccountStreamHead

log = get_logger(__name__)

SNAPSHOT_EVERY = 25
Kind = AccountEvent.Kind
STREAM_EVENT_TYPES = frozenset(
    {"account.created", "account.status_changed", "funds.reserved", "funds.released", "funds.captured",
     "funds.credited"}
)
ZERO = Decimal("0")


# --------------------------------------------------------------------------------------------- domain
@dataclass
class Fact:
    """One account-level fact derived from an integration event. / Hesap düzeyinde tek olgu."""

    account_id: uuid.UUID
    kind: str
    dedupe: str
    amount: Decimal = ZERO
    currency: str | None = None
    status: str | None = None


@dataclass
class AccountState:
    account_id: str
    currency: str | None = None
    status: str | None = None
    status_at: str | None = None
    available: Decimal = ZERO
    reserved: Decimal = ZERO
    version: int = 0
    opened_at: str | None = None
    last_event_at: str | None = None
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def balance(self) -> Decimal:
        return self.available + self.reserved

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["available"], data["reserved"] = str(self.available), str(self.reserved)
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> AccountState:
        values = dict(data)
        values["available"] = Decimal(values.get("available") or "0")
        values["reserved"] = Decimal(values.get("reserved") or "0")
        return cls(**values)


def apply(state: AccountState, kind: str, amount: Decimal, currency: str | None, status: str | None,
          occurred_at: datetime, seq: int, reserved_amount: Decimal = ZERO) -> AccountState:
    """Pure fold step. / Saf katlama adımı."""
    at = occurred_at.isoformat()
    if kind == Kind.OPENED:
        state.opened_at = state.opened_at or at
        state.currency = state.currency or currency
        if status and (state.status_at is None or at >= state.status_at):
            state.status, state.status_at = status, at
    elif kind == Kind.STATUS:
        if status and (state.status_at is None or at >= state.status_at):
            state.status, state.status_at = status, at
    elif kind == Kind.RESERVED:
        state.available -= amount
        state.reserved += amount
    elif kind == Kind.RELEASED:
        state.available += amount
        state.reserved -= amount
    elif kind == Kind.DEBITED:
        state.reserved -= amount
    elif kind == Kind.CREDITED:
        state.available += amount
    elif kind == Kind.ADJUSTED:
        state.available += amount
        state.reserved += reserved_amount
    state.currency = state.currency or currency
    state.version = max(state.version, seq)
    state.last_event_at = max(state.last_event_at or at, at)
    state.counts[kind] = state.counts.get(kind, 0) + 1
    return state


def facts_from(env: EventEnvelope) -> list[Fact]:
    """Translate one integration event into account facts. / Bir entegrasyon olayını hesap olgularına çevirir."""
    p = env.payload
    match env.event_type:
        case "account.created":
            e = AccountCreated.model_validate(p)
            return [Fact(e.account_id, Kind.OPENED, "opened", currency=e.currency, status=str(e.status))]
        case "account.status_changed":
            s = AccountStatusChanged.model_validate(p)
            return [Fact(s.account_id, Kind.STATUS, f"event:{env.event_id}", status=str(s.to_status))]
        case "funds.reserved":
            r = FundsReserved.model_validate(p)
            return [Fact(r.account_id, Kind.RESERVED, f"op:{r.operation_id}", r.amount, r.currency)]
        case "funds.released":
            rel = FundsReleased.model_validate(p)
            if not rel.released or rel.account_id is None or rel.amount <= 0:
                return []  # idempotent no-op on the account service side / hesap servisinde etkisiz
            return [Fact(rel.account_id, Kind.RELEASED, f"op:{rel.operation_id}", rel.amount, rel.currency)]
        case "funds.captured":
            c = FundsCaptured.model_validate(p)
            op = f"op:{c.operation_id}"
            facts = [Fact(c.source_account_id, Kind.DEBITED, op, c.amount, c.currency)]
            if c.destination_account_id is not None:
                facts.append(Fact(c.destination_account_id, Kind.CREDITED, op, c.destination_amount or c.amount,
                                  c.destination_currency or c.currency))
            return facts
        case "funds.credited":
            cr = FundsCredited.model_validate(p)
            return [Fact(cr.account_id, Kind.CREDITED, f"op:{cr.operation_id}", cr.amount, cr.currency)]
    return []


def _payment_id(env: EventEnvelope) -> uuid.UUID | None:
    value = env.payload.get("payment_id")
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


# --------------------------------------------------------------------------------------------- append
def record_account_events(env: EventEnvelope) -> int:
    """Append the event's facts to the account streams (caller provides the transaction). Returns facts added.

    Olayın olgularını hesap akışlarına ekler (işlemi çağıran sağlar). Eklenen olgu sayısını döner."""
    facts = facts_from(env)
    added = 0
    # Lock the heads in a fixed order (two accounts per capture) to keep lock order consistent.
    # Akış başları sabit sırada kilitlenir (tahsilatta iki hesap) – kilit sırası tutarlı kalır.
    for fact in sorted(facts, key=lambda f: str(f.account_id)):
        added += _append(fact, env)
    return added


def _append(fact: Fact, env: EventEnvelope) -> int:
    AccountStreamHead.objects.bulk_create([AccountStreamHead(account_id=fact.account_id)], ignore_conflicts=True)
    head = AccountStreamHead.objects.select_for_update().get(account_id=fact.account_id)
    if AccountEvent.objects.filter(account_id=fact.account_id, kind=fact.kind, dedupe_key=fact.dedupe).exists():
        return 0  # same operation already in the stream (redelivery or re-sent command) / operasyon zaten akışta
    seq = head.last_seq + 1
    AccountEvent.objects.create(
        account_id=fact.account_id, seq=seq, kind=fact.kind, amount=fact.amount, currency=fact.currency,
        status=fact.status, source_event_id=env.event_id, source_event_type=env.event_type, dedupe_key=fact.dedupe,
        payment_id=_payment_id(env), occurred_at=env.occurred_at,
    )
    head.last_seq = seq
    head.save(update_fields=["last_seq"])
    if seq % SNAPSHOT_EVERY == 0:
        take_snapshot(fact.account_id, seq)
    return 1


# --------------------------------------------------------------------------------------------- read
@dataclass
class Replay:
    state: AccountState
    snapshot_seq: int  # 0 = folded from the first event / 0 = ilk olaydan katlandı
    replayed: int


def _fold(account_id: uuid.UUID, base: AccountSnapshot | None, at: datetime | None) -> Replay:
    state = AccountState.from_json(base.state) if base else AccountState(account_id=str(account_id))
    events = AccountEvent.objects.filter(account_id=account_id, seq__gt=base.seq if base else 0)
    if at is not None:
        events = events.filter(occurred_at__lte=at)
    replayed = 0
    for e in events.order_by("seq").iterator():
        apply(state, e.kind, e.amount, e.currency, e.status, e.occurred_at, e.seq, e.reserved_amount)
        replayed += 1
    return Replay(state, base.seq if base else 0, replayed)


def state_at(account_id: uuid.UUID, at: datetime | None = None) -> Replay | None:
    """Current state (``at=None``) or the state as of ``at``; None for an unknown account.

    Güncel durum (``at=None``) veya ``at`` anındaki durum; bilinmeyen hesap için None."""
    if not AccountEvent.objects.filter(account_id=account_id).exists():
        return None
    snapshots = AccountSnapshot.objects.filter(account_id=account_id)
    if at is not None:
        snapshots = snapshots.filter(max_occurred_at__lte=at)
    return _fold(account_id, snapshots.order_by("-seq").first(), at)


def take_snapshot(account_id: uuid.UUID, seq: int) -> AccountSnapshot:
    """Fold events 1..seq (from the previous snapshot) and store the state. / Durumu saklar."""
    base = AccountSnapshot.objects.filter(account_id=account_id, seq__lt=seq).order_by("-seq").first()
    state = AccountState.from_json(base.state) if base else AccountState(account_id=str(account_id))
    events = AccountEvent.objects.filter(account_id=account_id, seq__gt=base.seq if base else 0, seq__lte=seq)
    newest = parse_datetime(base.state["last_event_at"]) if base and base.state.get("last_event_at") else None
    for e in events.order_by("seq"):
        apply(state, e.kind, e.amount, e.currency, e.status, e.occurred_at, e.seq, e.reserved_amount)
        newest = max(newest, e.occurred_at) if newest else e.occurred_at
    snapshot, _ = AccountSnapshot.objects.update_or_create(
        account_id=account_id, seq=seq,
        defaults={"state": state.to_json(), "max_occurred_at": newest or timezone.now()},
    )
    return snapshot


def history(account_id: uuid.UUID, limit: int = 50) -> list[AccountEvent]:
    return list(AccountEvent.objects.filter(account_id=account_id).order_by("-seq")[:limit])


_CURRENT_BALANCES_SQL = """
WITH snap AS (
    SELECT DISTINCT ON (account_id) account_id, seq, state
    FROM account_snapshots ORDER BY account_id, seq DESC
)
SELECT h.account_id::text,
       COALESCE((snap.state->>'available')::numeric, 0) + COALESCE(SUM(CASE e.kind
           WHEN 'RESERVED' THEN -e.amount WHEN 'RELEASED' THEN e.amount WHEN 'CREDITED' THEN e.amount
           WHEN 'ADJUSTED' THEN e.amount ELSE 0 END), 0),
       COALESCE((snap.state->>'reserved')::numeric, 0) + COALESCE(SUM(CASE e.kind
           WHEN 'RESERVED' THEN e.amount WHEN 'RELEASED' THEN -e.amount WHEN 'DEBITED' THEN -e.amount
           WHEN 'ADJUSTED' THEN e.reserved_amount ELSE 0 END), 0),
       h.last_seq, COALESCE(snap.seq, 0), MAX(e.recorded_at)
FROM account_stream_heads h
LEFT JOIN snap ON snap.account_id = h.account_id
LEFT JOIN account_events e ON e.account_id = h.account_id AND e.seq > COALESCE(snap.seq, 0)
GROUP BY h.account_id, snap.state, snap.seq, h.last_seq
"""


def current_balances() -> dict[str, dict[str, Any]]:
    """Every stream's current balances = latest snapshot + the events after it, in one query (reconciliation).

    Her akışın güncel bakiyesi = son anlık görüntü + sonrasındaki olaylar, tek sorguda (mutabakat)."""
    from django.db import connection

    with connection.cursor() as cur:
        cur.execute(_CURRENT_BALANCES_SQL)
        return {
            account_id: {"available": Decimal(available), "reserved": Decimal(reserved), "version": version,
                         "snapshot_seq": snapshot_seq, "tail_recorded_at": tail_at}
            for account_id, available, reserved, version, snapshot_seq, tail_at in cur.fetchall()
        }


# ------------------------------------------------------------------------------------- maintenance
def rebuild_snapshots(account_id: uuid.UUID | None = None) -> int:
    """Drop and recompute snapshots from the streams. / Anlık görüntüleri akışlardan yeniden hesaplar."""
    heads = AccountStreamHead.objects.all()
    if account_id is not None:
        heads = heads.filter(account_id=account_id)
    count = 0
    for head in heads.iterator():
        with transaction.atomic():
            AccountSnapshot.objects.filter(account_id=head.account_id).delete()
            for seq in range(SNAPSHOT_EVERY, head.last_seq + 1, SNAPSHOT_EVERY):
                take_snapshot(head.account_id, seq)
                count += 1
    return count


def backfill_from_event_log(batch: int = 2000) -> int:
    """Replay the retained event log into the streams (idempotent). / Olay günlüğünü akışlara yeniden oynatır."""
    from events.models import EventLog

    added = 0
    last_id = 0
    while True:
        rows = list(EventLog.objects.filter(id__gt=last_id, is_dlq=False, event_type__in=STREAM_EVENT_TYPES)
                    .order_by("id").values("id", "event_id", "event_type", "schema_version", "occurred_at",
                                           "correlation_id", "producer", "key", "payload")[:batch])
        if not rows:
            return added
        with transaction.atomic():
            for row in rows:
                env = EventEnvelope(event_id=row["event_id"], event_type=row["event_type"],
                                    schema_version=row["schema_version"], occurred_at=row["occurred_at"],
                                    correlation_id=row["correlation_id"] or "backfill",
                                    producer=row["producer"] or "unknown", key=row["key"] or "-",
                                    payload=row["payload"])
                try:
                    added += record_account_events(env)
                except ValueError as exc:  # schema-invalid historical payload: skip, keep going
                    log.warning("account_stream_backfill_skipped", event_id=str(row["event_id"]), error=str(exc))
        last_id = rows[-1]["id"]


def correct_from_report(report_id: uuid.UUID, reason: str, *, apply: bool = False) -> list[dict[str, Any]]:
    """Plan (or append) ADJUSTED facts for the HIGH ``event_sourced_balances`` findings of a reconciliation report.

    Bir mutabakat raporunun HIGH ``event_sourced_balances`` bulguları için ADJUSTED olgularını planlar (veya ekler).
    The delta is ``account service − model`` as measured by that report; the fact is stamped with the report time
    and identified by the report, so running it twice adds nothing. Dry run unless ``apply``.
    Fark raporun ölçtüğü ``hesap servisi − model``dir; iki kez çalıştırmak bir şey eklemez. ``apply`` yoksa önizleme.
    """
    from reconciliation.models import Discrepancy, ReconciliationReport

    if not reason.strip():
        raise ValueError("a reason is required / gerekçe zorunlu")
    report = ReconciliationReport.objects.get(pk=report_id)
    plan: list[dict[str, Any]] = []
    for d in Discrepancy.objects.filter(report=report, check_name="event_sourced_balances", severity="HIGH"):
        info = d.details or {}
        delta_available = Decimal(info["available_balance"]) - Decimal(info["model_available"])
        delta_reserved = Decimal(info["reserved_balance"]) - Decimal(info["model_reserved"])
        plan.append({"account_id": d.resource_id, "available_delta": str(delta_available),
                     "reserved_delta": str(delta_reserved), "currency": info.get("currency")})
        if not apply:
            continue
        with transaction.atomic():
            account_id = uuid.UUID(d.resource_id)
            AccountStreamHead.objects.bulk_create([AccountStreamHead(account_id=account_id)], ignore_conflicts=True)
            head = AccountStreamHead.objects.select_for_update().get(account_id=account_id)
            key = f"adjust:{report.id}"
            if AccountEvent.objects.filter(account_id=account_id, kind=Kind.ADJUSTED, dedupe_key=key).exists():
                continue
            head.last_seq += 1
            AccountEvent.objects.create(
                account_id=account_id, seq=head.last_seq, kind=Kind.ADJUSTED, amount=delta_available,
                reserved_amount=delta_reserved, currency=info.get("currency"), reason=reason[:2000],
                source_event_id=report.id, source_event_type="reconciliation.correction", dedupe_key=key,
                occurred_at=report.started_at,
            )
            head.save(update_fields=["last_seq"])
            if head.last_seq % SNAPSHOT_EVERY == 0:
                take_snapshot(account_id, head.last_seq)
        log.warning("account_stream_corrected", account_id=d.resource_id, report_id=str(report.id),
                    available_delta=str(delta_available), reserved_delta=str(delta_reserved), reason=reason[:200])
    return plan


def stream_stats() -> dict[str, Any]:
    agg = AccountStreamHead.objects.aggregate(max_seq=Max("last_seq"))
    return {"accounts": AccountStreamHead.objects.count(), "events": AccountEvent.objects.count(),
            "snapshots": AccountSnapshot.objects.count(), "longest_stream": agg["max_seq"] or 0}
