"""Dashboard metrics, time series, Kafka lag, statements and report querysets.

Gösterge metrikleri, zaman serileri, Kafka gecikmesi, hesap ekstreleri ve rapor sorguları.
All figures come from Kafka projections (eventually consistent). / Tüm değerler Kafka projeksiyonlarından gelir.
"""

from __future__ import annotations

import math
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db.models import (
    Avg,
    BigIntegerField,
    Count,
    F,
    Func,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
)
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from finflow_common.auth.principal import Principal
from finflow_common.events.schemas import FraudDecision, PaymentStatus, RiskLevel
from finflow_common.logging import get_logger
from finflow_common.messaging.topics import consumer_lag
from finflow_common.money import format_amount

from projections.models import AccountDirectory, FraudFact, LedgerLineFact, PaymentFact, SagaFact
from projections.services import ACTIVE_SAGA_STATUSES, PENDING_STATUSES
from reconciliation.clients import orchestrator_stats_client
from reporting_service.api_utils import isoformat

log = get_logger(__name__)

KAFKA_LAG_CACHE_KEY = "dashboard:kafka_lag"
ACTIVE_SAGAS_CACHE_KEY = "dashboard:active_sagas"
MAX_TIMESERIES_BUCKETS = 2000
ZERO = Decimal("0")


# --------------------------------------------------------------------------------------------------
# Scoping (ARCHITECTURE §10.3 object-level rule) / Kapsam (nesne düzeyi kural)
# --------------------------------------------------------------------------------------------------
def customer_account_ids(customer_id: uuid.UUID) -> QuerySet:
    return AccountDirectory.objects.filter(customer_id=customer_id).values("account_id")


def payments_in_scope(principal: Principal) -> QuerySet[PaymentFact]:
    """Staff: every payment. Customer: payments they initiated or that touch one of their accounts.

    Personel: tüm ödemeler. Müşteri: başlattığı veya hesaplarından birine dokunan ödemeler.
    """
    qs = PaymentFact.objects.all()
    if not principal.is_customer:
        return qs
    uid = principal.user_id
    own = customer_account_ids(uid)
    return qs.filter(
        Q(initiator_id=uid) | Q(source_customer_id=uid) | Q(destination_customer_id=uid)
        | Q(source_account_id__in=own) | Q(destination_account_id__in=own)
    )


def fraud_in_scope(principal: Principal) -> QuerySet[FraudFact]:
    qs = FraudFact.objects.all()
    if principal.is_customer:
        qs = qs.filter(payment_id__in=payments_in_scope(principal).values("payment_id"))
    return qs


# --------------------------------------------------------------------------------------------------
# Kafka lag + active sagas (cached) / Kafka gecikmesi + aktif sagalar (önbellekli)
# --------------------------------------------------------------------------------------------------
def fetch_consumer_lag() -> list[dict[str, Any]]:
    """Probe the broker quickly, then compute lag for every consumer group (may raise).

    Önce broker'a hızlıca erişimi dener, ardından tüm tüketici gruplarının gecikmesini hesaplar.
    """
    from confluent_kafka.admin import AdminClient

    timeout = settings.KAFKA_LAG_TIMEOUT_SECONDS
    AdminClient({"bootstrap.servers": settings.KAFKA_BOOTSTRAP_SERVERS}).list_topics(timeout=timeout)
    return consumer_lag(settings.KAFKA_BOOTSTRAP_SERVERS, timeout=timeout)


def get_kafka_lag() -> dict[str, Any] | None:
    """``{"items": [...], "total_lag": n}`` or ``None`` when Kafka is unreachable (cached, incl. failures)."""
    cached = cache.get(KAFKA_LAG_CACHE_KEY)
    if cached is not None:
        return cached["value"]
    try:
        rows = fetch_consumer_lag()
        value: dict[str, Any] | None = {"items": rows, "total_lag": sum(int(r["lag"]) for r in rows)}
    except Exception as exc:  # noqa: BLE001
        log.warning("kafka_lag_unavailable", error=str(exc))
        value = None
    cache.set(KAFKA_LAG_CACHE_KEY, {"value": value}, settings.KAFKA_LAG_CACHE_SECONDS)
    return value


def get_active_sagas() -> tuple[int, str]:
    """Active sagas from the orchestrator internal stats API; fallback: ``saga_facts`` projection.

    Aktif saga sayısı orkestratörün iç istatistik API'sinden; erişilemezse ``saga_facts`` projeksiyonundan.
    """
    cached = cache.get(ACTIVE_SAGAS_CACHE_KEY)
    if cached is not None:
        return cached
    try:
        data = orchestrator_stats_client().get("/internal/v1/sagas/stats")
        result = (int(data["active"]), "orchestrator")
    except Exception as exc:  # noqa: BLE001
        log.info("orchestrator_stats_unavailable", error=str(exc))
        result = (SagaFact.objects.filter(status__in=ACTIVE_SAGA_STATUSES).count(), "projection")
    cache.set(ACTIVE_SAGAS_CACHE_KEY, result, settings.ACTIVE_SAGAS_CACHE_SECONDS)
    return result


# --------------------------------------------------------------------------------------------------
# Dashboard / Gösterge paneli
# --------------------------------------------------------------------------------------------------
def dashboard_metrics(principal: Principal, window_key: str, window: timedelta,
                      now: datetime | None = None) -> dict[str, Any]:
    """Metrics over payments created in the window (docs/api.md §8).

    * success_rate = completed / (completed + failed)
    * avg_processing_latency_ms = mean latency of COMPLETED payments
    * transactions_per_second = payments created in window / window seconds
    """
    now = now or timezone.now()
    since = now - window
    payments = payments_in_scope(principal).filter(created_at__gte=since, created_at__lte=now)
    agg = payments.aggregate(
        total=Count("payment_id"),
        completed=Count("payment_id", filter=Q(status=PaymentStatus.COMPLETED)),
        failed=Count("payment_id", filter=Q(status=PaymentStatus.FAILED)),
        pending=Count("payment_id", filter=Q(status__in=PENDING_STATUSES)),
        latency=Avg("processing_latency_ms",
                    filter=Q(status=PaymentStatus.COMPLETED, processing_latency_ms__isnull=False)),
    )
    volume = (
        payments.filter(status=PaymentStatus.COMPLETED)
        .values("currency")
        .annotate(amount=Sum("amount"))
        .order_by("currency")
    )
    fraud = fraud_in_scope(principal).filter(checked_at__gte=since, checked_at__lte=now)
    risk = {level.value: 0 for level in RiskLevel}
    for row in fraud.exclude(risk_level__isnull=True).values("risk_level").annotate(n=Count("payment_id")):
        risk[row["risk_level"]] = row["n"]
    flagged = fraud.filter(
        Q(alert_id__isnull=False) | Q(decision__in=[FraudDecision.REVIEW, FraudDecision.REJECT])
    ).count()
    completed, failed = agg["completed"], agg["failed"]
    finished = completed + failed
    result: dict[str, Any] = {
        "window": window_key,
        "scope": "customer" if principal.is_customer else "global",
        "total_volume": [{"currency": v["currency"], "amount": format_amount(v["amount"] or ZERO)} for v in volume],
        "total_transactions": agg["total"],
        "successful_transactions": completed,
        "failed_transactions": failed,
        "pending_transactions": agg["pending"],
        "success_rate": round(completed / finished, 4) if finished else 0.0,
        "avg_processing_latency_ms": round(float(agg["latency"]), 1) if agg["latency"] is not None else 0.0,
        "transactions_per_second": round(agg["total"] / window.total_seconds(), 4),
        "flagged_transactions": flagged,
        "risk_distribution": risk,
        "kafka_consumer_lag": None,
        "active_sagas": None,
        "active_sagas_source": None,
        "generated_at": isoformat(now),
    }
    if not principal.is_customer:
        lag = get_kafka_lag()
        result["kafka_consumer_lag"] = lag["total_lag"] if lag is not None else None
        result["active_sagas"], result["active_sagas_source"] = get_active_sagas()
    return result


class _BucketEpoch(Func):
    """``floor(epoch(ts) / size) * size`` – works on every PostgreSQL version."""

    output_field = BigIntegerField()

    def __init__(self, expression: Any, size: int) -> None:
        size = int(size)
        super().__init__(expression)
        self.template = f"(floor(extract(epoch from %(expressions)s) / {size}) * {size})::bigint"


def timeseries(principal: Principal, window: timedelta, bucket_seconds: int,
               now: datetime | None = None) -> list[dict[str, Any]]:
    """Payments per bucket (by ``created_at``) with their current outcome; empty buckets are zero-filled.

    Kova başına ödemeler (``created_at``'e göre) ve güncel sonuçları; boş kovalar sıfırla doldurulur.
    """
    now = now or timezone.now()
    since = now - window
    first = math.floor(since.timestamp() / bucket_seconds) * bucket_seconds
    last = math.floor(now.timestamp() / bucket_seconds) * bucket_seconds
    count = (last - first) // bucket_seconds + 1
    if count > MAX_TIMESERIES_BUCKETS:
        raise ValidationError({"bucket": [f"Too many buckets ({count}); choose a larger bucket"]})
    rows = (
        payments_in_scope(principal)
        .filter(created_at__gte=since, created_at__lte=now)
        .annotate(bucket=_BucketEpoch(F("created_at"), bucket_seconds))
        .values("bucket")
        .annotate(
            volume=Count("payment_id"),
            completed=Count("payment_id", filter=Q(status=PaymentStatus.COMPLETED)),
            failed=Count("payment_id", filter=Q(status=PaymentStatus.FAILED)),
            pending=Count("payment_id", filter=Q(status__in=PENDING_STATUSES)),
        )
        .order_by("bucket")
    )
    by_bucket = {int(r["bucket"]): r for r in rows}
    items = []
    for i in range(count):
        epoch = first + i * bucket_seconds
        r = by_bucket.get(epoch, {})
        items.append({
            "bucket_start": isoformat(datetime.fromtimestamp(epoch, UTC)),
            "volume": r.get("volume", 0),
            "completed": r.get("completed", 0),
            "failed": r.get("failed", 0),
            "pending": r.get("pending", 0),
        })
    return items


# --------------------------------------------------------------------------------------------------
# Statements / Hesap ekstresi
# --------------------------------------------------------------------------------------------------
def account_owner(account_id: uuid.UUID) -> tuple[bool, uuid.UUID | None, str | None]:
    """``(known, customer_id, currency)`` from the directory or ledger lines. / Hesap sahibi bilgisi."""
    entry = AccountDirectory.objects.filter(account_id=account_id).first()
    line = LedgerLineFact.objects.filter(account_ref=str(account_id)).order_by("posted_at").first()
    if entry is None and line is None:
        return False, None, None
    customer = (entry.customer_id if entry else None) or (line.customer_id if line else None)
    currency = (entry.currency if entry else None) or (line.currency if line else None)
    return True, customer, currency


def _signed(direction: str, amount: Decimal) -> Decimal:
    """Customer accounts are CREDIT-normal liabilities: balance = credits − debits (ARCHITECTURE §9).

    Müşteri hesapları alacak bakiyeli yükümlülüklerdir: bakiye = alacaklar − borçlar.
    """
    return amount if direction == "CREDIT" else -amount


def build_statement(account_id: uuid.UUID, date_from: datetime, date_to_exclusive: datetime,
                    currency: str | None = None) -> dict[str, Any]:
    """Statement with opening balance = last ``balance_after`` before ``date_from`` (else Σ before).

    Açılış bakiyesi = ``date_from`` öncesindeki son ``balance_after`` (yoksa önceki satırların toplamı).
    Closing balance = balance after the last line of the period (or the opening balance when empty).
    Kapanış bakiyesi = dönemin son satırından sonraki bakiye (satır yoksa açılış bakiyesi).
    """
    ref = str(account_id)
    lines_qs = LedgerLineFact.objects.filter(account_ref=ref)
    before = lines_qs.filter(posted_at__lt=date_from)
    anchor = before.exclude(balance_after__isnull=True).order_by("-posted_at", "-id").first()
    if anchor is not None:
        opening = anchor.balance_after
        # Lines after the anchor without balance_after (rare) are folded in. / Nadir durum.
        for line in before.filter(balance_after__isnull=True, posted_at__gte=anchor.posted_at).exclude(
                pk=anchor.pk).order_by("posted_at", "id"):
            opening += _signed(line.direction, line.amount)
    else:
        sums = before.aggregate(credits=Sum("amount", filter=Q(direction="CREDIT")),
                                debits=Sum("amount", filter=Q(direction="DEBIT")))
        opening = (sums["credits"] or ZERO) - (sums["debits"] or ZERO)

    period = list(
        lines_qs.filter(posted_at__gte=date_from, posted_at__lt=date_to_exclusive)
        .annotate(description=Subquery(
            PaymentFact.objects.filter(payment_id=OuterRef("payment_id")).values("description")[:1]))
        .order_by("posted_at", "id")[: settings.STATEMENT_MAX_LINES]
    )
    running = opening
    total_debits = total_credits = ZERO
    lines = []
    for line in period:
        running += _signed(line.direction, line.amount)
        if line.balance_after is not None:
            running = line.balance_after  # authoritative ledger value / defterin yetkili değeri
        if line.direction == "CREDIT":
            total_credits += line.amount
        else:
            total_debits += line.amount
        lines.append({
            "posted_at": line.posted_at,
            "reference": line.reference,
            "entry_type": line.entry_type,
            "payment_id": line.payment_id,
            "description": line.description or f"{line.entry_type.title()} {line.reference}",
            "direction": line.direction,
            "amount": line.amount,
            "balance_after": running,
        })
        currency = currency or line.currency
    return {
        "account_id": account_id,
        "currency": currency,
        "date_from": date_from,
        "date_to": date_to_exclusive,
        "opening_balance": opening,
        "closing_balance": running,
        "total_debits": total_debits,
        "total_credits": total_credits,
        "line_count": len(lines),
        "lines": lines,
    }


# --------------------------------------------------------------------------------------------------
# Fraud alerts report queryset / Dolandırıcılık uyarıları raporu
# --------------------------------------------------------------------------------------------------
def fraud_alerts_queryset() -> QuerySet[FraudFact]:
    """Flagged assessments (alert raised, REVIEW or REJECT) + payment amount/currency/customer."""
    payment = PaymentFact.objects.filter(payment_id=OuterRef("payment_id"))
    return (
        FraudFact.objects.filter(Q(alert_id__isnull=False)
                                 | Q(decision__in=[FraudDecision.REVIEW, FraudDecision.REJECT]))
        .annotate(
            amount=Subquery(payment.values("amount")[:1]),
            currency=Subquery(payment.values("currency")[:1]),
            customer_id=Subquery(payment.values("initiator_id")[:1]),
        )
    )
