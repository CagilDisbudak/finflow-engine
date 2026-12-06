"""Idempotent, order-tolerant projection handlers and read-model maintenance.

İdempotent ve sıra toleranslı projeksiyon işleyicileri ve okuma modeli bakımı.

Kafka orders messages only per key *within* a topic; there is no ordering across topics
(ARCHITECTURE §7.2). ``payment.status_changed`` may therefore arrive before ``payment.requested``,
``fraud.reviewed`` before ``fraud.checked`` and ``account.created`` after the payments that use the
account. Every handler below:

* creates the row on first sight (whatever event comes first) with ``INSERT … ON CONFLICT DO NOTHING``
  and then locks it (``SELECT … FOR UPDATE``) so concurrent workers cannot lose updates;
* *merges* immutable facts (amount, accounts, timestamps) – fill-if-missing, never overwrite with nulls;
* applies mutable state (status) only if the event is **newer** (event timestamp, tie broken by
  lifecycle rank) – so redelivered or out-of-order events never move a status backwards.

Kafka yalnızca bir topic içinde anahtar bazında sıralama garanti eder; topic'ler arasında sıra yoktur.
Bu nedenle her işleyici satırı ilk gördüğü olayla oluşturur, değişmez bilgileri birleştirir (boş olanları
doldurur) ve değişken durumu (status) yalnızca olay **daha yeniyse** uygular. Böylece tekrar gelen veya
sırası bozuk olaylar durumu asla geriye taşımaz.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal

from django.db import models, transaction
from django.db.models import Avg, Count, Q, Sum
from django.db.models.functions import TruncDate
from django.utils import timezone
from pydantic import ValidationError

from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import (
    AccountCreated,
    AccountStatusChanged,
    FraudChecked,
    FraudReviewed,
    LedgerPosted,
    PaymentLifecycleEvent,
    PaymentRequested,
    PaymentStatus,
    SagaStateChanged,
    SagaStatus,
)
from finflow_common.logging import get_logger
from finflow_common.messaging.errors import NonRetryableError

from projections.event_sourcing import STREAM_EVENT_TYPES, record_account_events
from projections.models import (
    AccountDirectory,
    DailySummary,
    FraudFact,
    LedgerLineFact,
    PaymentFact,
    SagaFact,
)

log = get_logger(__name__)

# --------------------------------------------------------------------------------------------------
# Status vocabularies / Durum sözlükleri
# --------------------------------------------------------------------------------------------------
#: Processing finished (latency end). / İşleme bitti (gecikme sonu).
FINISHED_STATUSES = frozenset({PaymentStatus.COMPLETED, PaymentStatus.FAILED, PaymentStatus.CANCELLED})
#: Non-terminal statuses = "pending" on the dashboard. / Terminal olmayan durumlar = "bekleyen".
PENDING_STATUSES: tuple[str, ...] = (
    PaymentStatus.CREATED,
    PaymentStatus.VALIDATING,
    PaymentStatus.FRAUD_CHECK,
    PaymentStatus.FUNDS_RESERVED,
    PaymentStatus.PROCESSING,
    PaymentStatus.REVERSING,
)
#: Lifecycle rank, used only to break timestamp ties. / Yalnızca zaman eşitliğini bozmak için sıra.
PAYMENT_STATUS_RANK: dict[str, int] = {
    PaymentStatus.CREATED: 0,
    PaymentStatus.VALIDATING: 1,
    PaymentStatus.FRAUD_CHECK: 2,
    PaymentStatus.FUNDS_RESERVED: 3,
    PaymentStatus.PROCESSING: 4,
    PaymentStatus.COMPLETED: 5,
    PaymentStatus.FAILED: 5,
    PaymentStatus.CANCELLED: 5,
    PaymentStatus.REVERSING: 6,
    PaymentStatus.REVERSED: 7,
}
ACTIVE_SAGA_STATUSES: tuple[str, ...] = (SagaStatus.RUNNING, SagaStatus.AWAITING_REVIEW, SagaStatus.COMPENSATING)
TERMINAL_SAGA_STATUSES = frozenset({SagaStatus.COMPLETED, SagaStatus.FAILED, SagaStatus.CANCELLED})
SAGA_STATUS_RANK: dict[str, int] = {
    SagaStatus.RUNNING: 0,
    SagaStatus.AWAITING_REVIEW: 1,
    SagaStatus.COMPENSATING: 2,
    SagaStatus.STUCK: 3,
    SagaStatus.COMPLETED: 4,
    SagaStatus.FAILED: 4,
    SagaStatus.CANCELLED: 4,
}


# --------------------------------------------------------------------------------------------------
# Helpers / Yardımcılar
# --------------------------------------------------------------------------------------------------
def _locked[M: models.Model](model: type[M], pk: uuid.UUID) -> M:
    """Create-if-missing then lock the row (must run inside ``transaction.atomic``).

    Satırı yoksa oluşturur ve kilitler (``transaction.atomic`` içinde çalışmalıdır).
    """
    pk_name = model._meta.pk.name
    model.objects.bulk_create([model(**{pk_name: pk})], ignore_conflicts=True)
    return model.objects.select_for_update().get(**{pk_name: pk})


def _min_dt(current: datetime | None, candidate: datetime | None) -> datetime | None:
    if current is None:
        return candidate
    if candidate is None:
        return current
    return min(current, candidate)


def _is_newer(new_at: datetime, new_rank: int, cur_at: datetime | None, cur_rank: int) -> bool:
    """Latest-wins rule: newer timestamp, or same timestamp and higher lifecycle rank.

    En yeni kazanır: daha yeni zaman damgası veya aynı zamanda daha ileri yaşam döngüsü sırası.
    """
    if cur_at is None:
        return True
    if new_at != cur_at:
        return new_at > cur_at
    return new_rank > cur_rank


def _customer_of(account_id: uuid.UUID | None) -> uuid.UUID | None:
    if account_id is None:
        return None
    return AccountDirectory.objects.filter(account_id=account_id).values_list("customer_id", flat=True).first()


def _as_uuid(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError):
        return None


def _backfill_customer(account_id: uuid.UUID, customer_id: uuid.UUID | None) -> None:
    """Late ``account.created``: fill customer ids on facts that arrived earlier.

    Geç gelen ``account.created``: daha önce gelen kayıtlara müşteri kimliğini doldurur.
    """
    if customer_id is None:
        return
    PaymentFact.objects.filter(source_account_id=account_id, source_customer_id__isnull=True).update(
        source_customer_id=customer_id
    )
    PaymentFact.objects.filter(destination_account_id=account_id, destination_customer_id__isnull=True).update(
        destination_customer_id=customer_id
    )
    LedgerLineFact.objects.filter(account_ref=str(account_id), customer_id__isnull=True).update(
        customer_id=customer_id
    )


# --------------------------------------------------------------------------------------------------
# account_directory
# --------------------------------------------------------------------------------------------------
def apply_account_created(env: EventEnvelope) -> None:
    """account.created → directory row. / Hesap dizini satırı."""
    p = AccountCreated.model_validate(env.payload)
    row = _locked(AccountDirectory, p.account_id)
    row.customer_id = row.customer_id or p.customer_id
    row.currency = p.currency
    row.account_type = str(p.account_type)
    row.account_number_last4 = (p.account_number or "").replace(" ", "")[-4:] or None
    row.created_at = _min_dt(row.created_at, p.created_at)
    # A status change may already have been applied (out of order) – keep the newer one.
    # Durum değişikliği önceden uygulanmış olabilir (sırasız) – daha yeni olanı koru.
    if row.status_changed_at is None or p.created_at > row.status_changed_at:
        row.status = str(p.status)
        row.status_changed_at = p.created_at
    row.save()
    _backfill_customer(p.account_id, row.customer_id)


def apply_account_status_changed(env: EventEnvelope) -> None:
    """account.status_changed → latest status wins. / En yeni durum kazanır."""
    p = AccountStatusChanged.model_validate(env.payload)
    row = _locked(AccountDirectory, p.account_id)
    had_customer = row.customer_id is not None
    row.customer_id = row.customer_id or p.customer_id
    if row.status_changed_at is None or p.changed_at > row.status_changed_at:
        row.status = str(p.to_status)
        row.status_changed_at = p.changed_at
    row.save()
    if not had_customer:
        _backfill_customer(p.account_id, row.customer_id)


# --------------------------------------------------------------------------------------------------
# payment_facts
# --------------------------------------------------------------------------------------------------
def _merge_payment_identity(row: PaymentFact, p: PaymentRequested | PaymentLifecycleEvent,
                            created_at: datetime | None) -> None:
    """Fill immutable payment facts if still unknown. / Değişmez ödeme bilgilerini (boşsa) doldurur."""
    row.payment_type = row.payment_type or str(p.payment_type)
    if row.amount is None:
        row.amount = p.amount
    row.currency = row.currency or p.currency
    if row.destination_amount is None and p.destination_amount is not None:
        row.destination_amount = p.destination_amount
        row.destination_currency = p.destination_currency
    row.initiator_id = row.initiator_id or p.initiator_id
    row.source_account_id = row.source_account_id or p.source_account_id
    row.destination_account_id = row.destination_account_id or p.destination_account_id
    row.created_at = _min_dt(row.created_at, created_at)
    if row.source_customer_id is None:
        row.source_customer_id = _customer_of(row.source_account_id)
    if row.destination_customer_id is None:
        row.destination_customer_id = _customer_of(row.destination_account_id)


def _recompute_latency(row: PaymentFact) -> None:
    """Processing latency = first finished status − created_at (ms). / İşleme gecikmesi (ms)."""
    if row.finished_at and row.created_at:
        row.processing_latency_ms = max(int((row.finished_at - row.created_at).total_seconds() * 1000), 0)


def apply_payment_requested(env: EventEnvelope) -> None:
    """payment.requested → create/merge the fact; never touches an already-known status.

    payment.requested → kaydı oluşturur/birleştirir; bilinen bir durumu asla değiştirmez.
    """
    p = PaymentRequested.model_validate(env.payload)
    row = _locked(PaymentFact, p.payment_id)
    _merge_payment_identity(row, p, p.requested_at)
    row.description = row.description or p.description
    row.original_payment_id = row.original_payment_id or p.original_payment_id
    row.requested_seen = True
    _recompute_latency(row)
    row.save()


def apply_payment_status_changed(env: EventEnvelope) -> None:
    """payment.status_changed → merge timestamps/reasons, apply status only if newer.

    payment.status_changed → zaman damgalarını/nedenleri birleştirir, durumu yalnızca daha yeniyse uygular.
    """
    e = PaymentLifecycleEvent.model_validate(env.payload)
    to = str(e.to_status)
    row = _locked(PaymentFact, e.payment_id)
    _merge_payment_identity(row, e, e.created_at)
    # Order-independent facts / Sıradan bağımsız bilgiler
    if to == PaymentStatus.COMPLETED:
        row.completed_at = _min_dt(row.completed_at, e.changed_at)
    if to == PaymentStatus.FAILED:
        row.failed_at = _min_dt(row.failed_at, e.changed_at)
    if to in FINISHED_STATUSES:
        row.finished_at = _min_dt(row.finished_at, e.changed_at)
    if e.ledger_reference:
        row.ledger_reference = e.ledger_reference
    if to in (PaymentStatus.FAILED, PaymentStatus.CANCELLED) and (e.reason_code or e.reason):
        row.failure_code = e.reason_code or row.failure_code
        row.failure_reason = e.reason or row.failure_reason
    # Latest-wins status / En yeni durum kazanır
    if _is_newer(e.changed_at, PAYMENT_STATUS_RANK.get(to, 0), row.status_changed_at,
                 PAYMENT_STATUS_RANK.get(row.status, 0)):
        row.status = to
        row.status_changed_at = e.changed_at
    _recompute_latency(row)
    row.save()


# --------------------------------------------------------------------------------------------------
# ledger_line_facts
# --------------------------------------------------------------------------------------------------
def apply_ledger_posted(env: EventEnvelope) -> None:
    """ledger.posted → one fact per journal line; ``UNIQUE(entry_id, line_no)`` makes it idempotent.

    ledger.posted → her yevmiye satırı için bir kayıt; ``UNIQUE(entry_id, line_no)`` idempotent yapar.
    """
    lp = LedgerPosted.model_validate(env.payload)
    refs = [u for u in (_as_uuid(line.account_ref) for line in lp.lines) if u is not None]
    directory = dict(AccountDirectory.objects.filter(account_id__in=refs).values_list("account_id", "customer_id"))
    payment_id = lp.payment_id
    rows = []
    for no, line in enumerate(lp.lines, start=1):
        customer = line.customer_id or directory.get(_as_uuid(line.account_ref))
        rows.append(
            LedgerLineFact(
                entry_id=lp.entry_id,
                line_no=no,
                reference=lp.reference,
                entry_type=str(lp.entry_type),
                payment_id=payment_id,
                currency=line.currency or lp.currency,  # FX entries carry a currency per line
                account_ref=line.account_ref,
                ledger_account_id=line.ledger_account_id,
                customer_id=customer,
                direction=str(line.direction),
                amount=line.amount,
                balance_after=line.balance_after,
                reverses_reference=lp.reverses_reference,
                posted_at=lp.posted_at,
            )
        )
    LedgerLineFact.objects.bulk_create(rows, ignore_conflicts=True)


# --------------------------------------------------------------------------------------------------
# fraud_facts
# --------------------------------------------------------------------------------------------------
def apply_fraud_checked(env: EventEnvelope) -> None:
    """fraud.checked → assessment fields (review fields from an earlier fraud.reviewed are kept)."""
    f = FraudChecked.model_validate(env.payload)
    row = _locked(FraudFact, f.payment_id)
    row.assessment_id = f.assessment_id
    row.alert_id = row.alert_id or f.alert_id
    row.saga_id = row.saga_id or f.saga_id
    row.risk_score = f.risk_score
    row.risk_level = str(f.risk_level)
    row.decision = str(f.decision)
    row.anomaly_score = Decimal(str(round(f.anomaly_score, 6))) if f.anomaly_score is not None else None
    row.model_version = f.model_version
    row.rule_hits = [h.model_dump(mode="json") for h in f.rule_hits]
    row.checked_at = _min_dt(row.checked_at, env.occurred_at)
    row.save()


def apply_fraud_reviewed(env: EventEnvelope) -> None:
    """fraud.reviewed → analyst decision (may arrive before fraud.checked)."""
    r = FraudReviewed.model_validate(env.payload)
    row = _locked(FraudFact, r.payment_id)
    row.alert_id = row.alert_id or r.alert_id
    row.saga_id = row.saga_id or r.saga_id
    if row.reviewed_at is None or r.reviewed_at >= row.reviewed_at:
        row.review_decision = str(r.decision)
        row.reviewer_id = r.reviewer_id
        row.review_notes = r.notes
        row.reviewed_at = r.reviewed_at
    row.save()


# --------------------------------------------------------------------------------------------------
# saga_facts
# --------------------------------------------------------------------------------------------------
def apply_saga_state_changed(env: EventEnvelope) -> None:
    """saga.state_changed → latest status per saga. / Saga başına en son durum."""
    s = SagaStateChanged.model_validate(env.payload)
    status = str(s.status)
    row = _locked(SagaFact, s.saga_id)
    row.payment_id = row.payment_id or s.payment_id
    row.saga_type = row.saga_type or str(s.saga_type)
    row.started_at = _min_dt(row.started_at, s.occurred_at)
    if status in TERMINAL_SAGA_STATUSES:
        row.completed_at = _min_dt(row.completed_at, s.occurred_at)
    if _is_newer(s.occurred_at, SAGA_STATUS_RANK.get(status, 0), row.last_event_at,
                 SAGA_STATUS_RANK.get(row.status, 0)):
        row.status = status
        row.step = s.step
        row.step_status = s.step_status
        row.service = s.service
        row.attempts = s.attempts
        row.details = s.details
        row.last_event_at = s.occurred_at
    row.save()


# --------------------------------------------------------------------------------------------------
# Dispatch / Yönlendirme
# --------------------------------------------------------------------------------------------------
PROJECTORS: dict[str, Callable[[EventEnvelope], None]] = {
    "account.created": apply_account_created,
    "account.status_changed": apply_account_status_changed,
    "payment.requested": apply_payment_requested,
    "payment.status_changed": apply_payment_status_changed,
    "ledger.posted": apply_ledger_posted,
    "fraud.checked": apply_fraud_checked,
    "fraud.reviewed": apply_fraud_reviewed,
    "saga.state_changed": apply_saga_state_changed,
}


#: Every event type that updates a read model (projections + the event-sourced account streams).
#: Bir okuma modelini güncelleyen tüm olay tipleri (projeksiyonlar + olay kaynaklı hesap akışları).
PROJECTED_TYPES: frozenset[str] = frozenset(PROJECTORS) | STREAM_EVENT_TYPES


def apply_projection(env: EventEnvelope) -> bool:
    """Apply the projection for ``env`` (caller provides the transaction). Returns False if none.

    Schema-invalid payloads are permanent failures → ``NonRetryableError`` (DLQ).
    Şemaya uymayan içerikler kalıcı hatadır → ``NonRetryableError`` (DLQ).
    """
    projector = PROJECTORS.get(env.event_type)
    streamed = env.event_type in STREAM_EVENT_TYPES
    if projector is None and not streamed:
        return False
    try:
        if projector is not None:
            projector(env)
        if streamed:
            record_account_events(env)
    except ValidationError as exc:
        raise NonRetryableError(f"invalid {env.event_type} payload: {exc.error_count()} error(s)") from exc
    return True


# --------------------------------------------------------------------------------------------------
# Daily summary rollup / Günlük özet tablosu
# --------------------------------------------------------------------------------------------------
def refresh_daily_summaries(days: int = 3, *, now: datetime | None = None, full: bool = False) -> int:
    """Recompute ``daily_summaries`` for the last ``days`` days (or everything when ``full``/empty).

    Son ``days`` günün özetini yeniden hesaplar (tablo boşsa veya ``full`` ise tümünü).
    Day = UTC date of ``created_at``; volume and latency use COMPLETED payments only.
    """
    now = now or timezone.now()
    full = full or not DailySummary.objects.exists()
    start_day: date | None = None if full else (now - timedelta(days=max(days - 1, 0))).date()
    qs = PaymentFact.objects.filter(created_at__isnull=False, currency__isnull=False)
    if start_day is not None:
        qs = qs.filter(created_at__date__gte=start_day)
    completed = Q(status=PaymentStatus.COMPLETED)
    rows = (
        qs.annotate(day=TruncDate("created_at"))
        .values("day", "currency")
        .annotate(
            payment_count=Count("payment_id"),
            completed_count=Count("payment_id", filter=completed),
            failed_count=Count("payment_id", filter=Q(status=PaymentStatus.FAILED)),
            volume=Sum("amount", filter=completed),
            avg_latency=Avg("processing_latency_ms", filter=completed & Q(processing_latency_ms__isnull=False)),
        )
        .order_by("day", "currency")
    )
    objs = [
        DailySummary(
            date=r["day"],
            currency=r["currency"],
            payment_count=r["payment_count"],
            completed_count=r["completed_count"],
            failed_count=r["failed_count"],
            volume=r["volume"] or Decimal("0"),
            avg_latency_ms=Decimal(str(round(r["avg_latency"], 1))) if r["avg_latency"] is not None else None,
        )
        for r in rows
    ]
    with transaction.atomic():
        stale = DailySummary.objects.all() if start_day is None else DailySummary.objects.filter(date__gte=start_day)
        stale.delete()
        DailySummary.objects.bulk_create(objs)
    log.info("daily_summaries_refreshed", rows=len(objs), full=full)
    return len(objs)
