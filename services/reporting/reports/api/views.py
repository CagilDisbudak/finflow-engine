"""Dashboard + report endpoints with filters, pagination and ``format=csv|pdf`` downloads.

Gösterge ve rapor uç noktaları: filtreler, sayfalama ve ``format=csv|pdf`` indirme.
Authorization (ARCHITECTURE §10.3): customers see only their own data (404 on foreign objects);
staff report endpoints accept every staff role. / Müşteriler yalnızca kendi verilerini görür.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import django_filters
from django.conf import settings
from django.db.models import Q, QuerySet
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rest_framework import generics
from rest_framework.exceptions import ValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from finflow_common.drf_support import HasRole, principal_of
from finflow_common.errors import ApiError, ErrorCode, NotFound
from finflow_common.events.schemas import FraudDecision, PaymentStatus, PaymentType, RiskLevel

from projections import event_sourcing
from projections.models import DailySummary, FraudFact, PaymentFact
from reporting_service.api_utils import (
    STAFF_ROLES,
    parse_bound,
    parse_bucket,
    parse_day,
    parse_format,
    parse_uuid_param,
    parse_window,
    try_uuid,
)
from reporting_service.filters import DateRangeFilterSet, split_choices
from reports import services
from reports.api.serializers import (
    AccountEventSerializer,
    AccountStateSerializer,
    DailySummarySerializer,
    DashboardMetricsSerializer,
    FraudAlertFactSerializer,
    KafkaLagSerializer,
    PaymentFactSerializer,
    StatementSerializer,
    TimeseriesSerializer,
)
from reports.exports import Column, cell_text, export

FORMAT_PARAM = OpenApiParameter("format", str, enum=["json", "csv", "pdf"], description="json (default), csv, pdf")
FILE_RESPONSES = {
    200: OpenApiResponse(description="JSON, or a CSV/PDF file when format=csv|pdf"),
}
PAYMENT_STATUSES = frozenset(s.value for s in PaymentStatus)
PAYMENT_TYPES = frozenset(t.value for t in PaymentType)


def period_text(request: Request) -> str:
    start = request.query_params.get("date_from") or "…"
    end = request.query_params.get("date_to") or "…"
    if start == "…" and end == "…":
        return "All time / Tüm zamanlar"
    return f"{start} – {end}"


# --------------------------------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------------------------------
class DashboardMetricsView(APIView):
    @extend_schema(parameters=[OpenApiParameter("window", str, enum=["1h", "24h", "7d", "30d"])],
                   responses={200: DashboardMetricsSerializer}, summary="Dashboard metrics / Gösterge metrikleri")
    def get(self, request: Request) -> Response:
        key, window = parse_window(request.query_params.get("window"))
        return Response(services.dashboard_metrics(principal_of(request), key, window))


class DashboardTimeseriesView(APIView):
    @extend_schema(parameters=[OpenApiParameter("window", str, enum=["1h", "24h", "7d", "30d"]),
                               OpenApiParameter("bucket", str, enum=["1m", "5m", "15m", "1h", "6h", "1d"])],
                   responses={200: TimeseriesSerializer}, summary="Payment time series / Ödeme zaman serisi")
    def get(self, request: Request) -> Response:
        key, window = parse_window(request.query_params.get("window"))
        bucket_key, bucket_seconds = parse_bucket(request.query_params.get("bucket"), key)
        principal = principal_of(request)
        items = services.timeseries(principal, window, bucket_seconds)
        return Response({"window": key, "bucket": bucket_key,
                         "scope": "customer" if principal.is_customer else "global", "items": items})


class KafkaLagView(APIView):
    permission_classes = [HasRole(*STAFF_ROLES)]

    @extend_schema(responses={200: KafkaLagSerializer}, summary="Kafka consumer lag / Kafka tüketici gecikmesi")
    def get(self, request: Request) -> Response:
        lag = services.get_kafka_lag()
        if lag is None:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Kafka consumer lag is currently unavailable")
        return Response(lag)


# --------------------------------------------------------------------------------------------------
# Filters / Filtreler
# --------------------------------------------------------------------------------------------------
class PaymentFactFilter(DateRangeFilterSet):
    status = django_filters.CharFilter(method="filter_status", label="status (comma-separated)")
    payment_type = django_filters.CharFilter(method="filter_payment_type", label="payment_type (comma-separated)")
    currency = django_filters.CharFilter(method="filter_currency")
    account_id = django_filters.UUIDFilter(method="filter_account")
    initiator_id = django_filters.UUIDFilter(field_name="initiator_id")
    customer_id = django_filters.UUIDFilter(method="filter_customer")
    failure_code = django_filters.CharFilter(field_name="failure_code")
    min_amount = django_filters.NumberFilter(field_name="amount", lookup_expr="gte")
    max_amount = django_filters.NumberFilter(field_name="amount", lookup_expr="lte")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = PaymentFact
        fields: list[str] = []

    def filter_status(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(status__in=split_choices(value, PAYMENT_STATUSES, "status"))

    def filter_payment_type(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(payment_type__in=split_choices(value, PAYMENT_TYPES, "payment_type"))

    def filter_currency(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(currency=value.strip().upper())

    def filter_account(self, qs: QuerySet, name: str, value: Any) -> QuerySet:
        return qs.filter(Q(source_account_id=value) | Q(destination_account_id=value))

    def filter_customer(self, qs: QuerySet, name: str, value: Any) -> QuerySet:
        return qs.filter(Q(initiator_id=value) | Q(source_customer_id=value) | Q(destination_customer_id=value))

    def filter_search(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        value = value.strip()
        q = (Q(description__icontains=value) | Q(ledger_reference__icontains=value)
             | Q(failure_code__icontains=value) | Q(failure_reason__icontains=value))
        uid = try_uuid(value)
        if uid is not None:
            q |= Q(payment_id=uid) | Q(source_account_id=uid) | Q(destination_account_id=uid)
        elif len(value) >= 4:
            q |= Q(payment_id__icontains=value)
        return qs.filter(q)


class FraudAlertFilter(DateRangeFilterSet):
    date_field = "checked_at"
    risk_level = django_filters.CharFilter(method="filter_risk_level", label="risk_level (comma-separated)")
    decision = django_filters.CharFilter(method="filter_decision", label="decision (comma-separated)")
    status = django_filters.ChoiceFilter(
        method="filter_status",
        choices=[(s, s) for s in ("OPEN", "APPROVED", "REJECTED", "AUTO_APPROVED", "AUTO_REJECTED")],
    )
    min_score = django_filters.NumberFilter(field_name="risk_score", lookup_expr="gte")
    search = django_filters.CharFilter(method="filter_search")

    class Meta:
        model = FraudFact
        fields: list[str] = []

    def filter_risk_level(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(risk_level__in=split_choices(value, frozenset(r.value for r in RiskLevel), "risk_level"))

    def filter_decision(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(decision__in=split_choices(value, frozenset(d.value for d in FraudDecision), "decision"))

    def filter_status(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        unreviewed = Q(review_decision__isnull=True)
        mapping = {
            "OPEN": unreviewed & Q(decision=FraudDecision.REVIEW),
            "APPROVED": Q(review_decision="APPROVE"),
            "REJECTED": Q(review_decision="REJECT"),
            "AUTO_REJECTED": unreviewed & Q(decision=FraudDecision.REJECT),
            "AUTO_APPROVED": unreviewed & Q(decision=FraudDecision.APPROVE, alert_id__isnull=False),
        }
        return qs.filter(mapping[value])

    def filter_search(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        value = value.strip()
        uid = try_uuid(value)
        if uid is not None:
            return qs.filter(Q(payment_id=uid) | Q(alert_id=uid) | Q(assessment_id=uid))
        return qs.filter(Q(rule_hits__icontains=value) | Q(review_notes__icontains=value)
                         | Q(model_version__icontains=value))


class DailySummaryFilter(django_filters.FilterSet):
    date_from = django_filters.CharFilter(method="filter_from")
    date_to = django_filters.CharFilter(method="filter_to")
    currency = django_filters.CharFilter(method="filter_currency")

    class Meta:
        model = DailySummary
        fields: list[str] = []

    def filter_from(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        day = parse_day(value, "date_from")
        return qs.filter(date__gte=day) if day else qs

    def filter_to(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        day = parse_day(value, "date_to")
        return qs.filter(date__lte=day) if day else qs

    def filter_currency(self, qs: QuerySet, name: str, value: str) -> QuerySet:
        return qs.filter(currency=value.strip().upper())


# --------------------------------------------------------------------------------------------------
# Exportable list base / Dışa aktarılabilir liste tabanı
# --------------------------------------------------------------------------------------------------
class ExportableListView(generics.GenericAPIView):
    """Paginated JSON, or the full filtered result as CSV/PDF. / Sayfalı JSON veya CSV/PDF dosyası."""

    filter_backends = [DjangoFilterBackend, OrderingFilter]
    export_columns: list[Column] = []
    export_title: tuple[str, str] = ("Report", "Rapor")
    export_filename = "report"

    def export_row(self, obj: Any) -> dict[str, Any]:
        return {c.key: getattr(obj, c.key, None) for c in self.export_columns}

    def export_summary(self, objs: list[Any]) -> list[tuple[str, str]]:
        return [("Rows / Satır", str(len(objs)))]

    def get(self, request: Request) -> Response:
        fmt = parse_format(request.query_params.get("format"))
        qs = self.filter_queryset(self.get_queryset())
        if fmt == "json":
            page = self.paginate_queryset(qs)
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        limit = settings.REPORT_EXPORT_MAX_ROWS if fmt == "csv" else settings.REPORT_PDF_MAX_ROWS
        objs = list(qs[: limit + 1])
        truncated = len(objs) > limit
        objs = objs[:limit]
        return export(fmt, title_en=self.export_title[0], title_tr=self.export_title[1],
                      filename_base=self.export_filename, period=period_text(request), columns=self.export_columns,
                      rows=[self.export_row(o) for o in objs], summary=self.export_summary(objs),
                      truncated=truncated)


PAYMENT_COLUMNS = [
    Column("payment_id", "Payment ID", "Ödeme No", 2.4),
    Column("created_at", "Created", "Oluşturulma", 1.5),
    Column("payment_type", "Type", "Tür", 1.1),
    Column("status", "Status", "Durum", 1.1),
    Column("amount", "Amount", "Tutar", 1.0, numeric=True),
    Column("currency", "Currency", "Para Birimi", 0.7),
    Column("source_account_id", "Source Account", "Kaynak Hesap", 2.4),
    Column("destination_account_id", "Destination Account", "Hedef Hesap", 2.4),
    Column("description", "Description", "Açıklama", 1.6),
    Column("completed_at", "Completed", "Tamamlanma", 1.5),
    Column("processing_latency_ms", "Latency (ms)", "Gecikme (ms)", 0.8, numeric=True),
]


def _volume_summary(objs: list[PaymentFact]) -> list[tuple[str, str]]:
    totals: dict[str, Any] = {}
    for o in objs:
        if o.status == PaymentStatus.COMPLETED and o.amount is not None and o.currency:
            totals[o.currency] = totals.get(o.currency, 0) + o.amount
    summary = [("Rows / Satır", str(len(objs)))]
    if totals:
        summary.append(("Completed volume / Tamamlanan hacim",
                        ", ".join(f"{cell_text(v)} {k}" for k, v in sorted(totals.items()))))
    return summary


@extend_schema(parameters=[FORMAT_PARAM], responses={200: PaymentFactSerializer(many=True)},
               summary="Transaction history / İşlem geçmişi")
class TransactionsReportView(ExportableListView):
    serializer_class = PaymentFactSerializer
    filterset_class = PaymentFactFilter
    ordering_fields = ["created_at", "amount", "status", "completed_at", "processing_latency_ms"]
    ordering = ["-created_at"]
    export_columns = PAYMENT_COLUMNS
    export_title = ("Transactions Report", "İşlem Raporu")
    export_filename = "transactions"

    def get_queryset(self) -> QuerySet[PaymentFact]:
        if getattr(self, "swagger_fake_view", False):  # OpenAPI generation / şema üretimi
            return PaymentFact.objects.none()
        return services.payments_in_scope(principal_of(self.request))

    def export_summary(self, objs: list[Any]) -> list[tuple[str, str]]:
        return _volume_summary(objs)


@extend_schema(parameters=[FORMAT_PARAM], responses={200: PaymentFactSerializer(many=True)},
               summary="Failed payments / Başarısız ödemeler")
class FailedPaymentsReportView(ExportableListView):
    permission_classes = [HasRole(*STAFF_ROLES)]
    serializer_class = PaymentFactSerializer
    filterset_class = PaymentFactFilter
    ordering_fields = ["created_at", "failed_at", "amount"]
    ordering = ["-created_at"]
    export_columns = [
        Column("payment_id", "Payment ID", "Ödeme No", 2.4),
        Column("created_at", "Created", "Oluşturulma", 1.5),
        Column("failed_at", "Failed", "Başarısız Olma", 1.5),
        Column("payment_type", "Type", "Tür", 1.1),
        Column("amount", "Amount", "Tutar", 1.0, numeric=True),
        Column("currency", "Currency", "Para Birimi", 0.7),
        Column("initiator_id", "Initiator", "Başlatan", 2.4),
        Column("failure_code", "Reason Code", "Neden Kodu", 1.4),
        Column("failure_reason", "Reason", "Neden", 2.6),
    ]
    export_title = ("Failed Payments Report", "Başarısız Ödemeler Raporu")
    export_filename = "failed-payments"

    def get_queryset(self) -> QuerySet[PaymentFact]:
        return PaymentFact.objects.filter(status=PaymentStatus.FAILED)


@extend_schema(parameters=[FORMAT_PARAM], responses={200: FraudAlertFactSerializer(many=True)},
               summary="Fraud alerts report / Dolandırıcılık uyarıları raporu")
class FraudAlertsReportView(ExportableListView):
    permission_classes = [HasRole(*STAFF_ROLES)]
    serializer_class = FraudAlertFactSerializer
    filterset_class = FraudAlertFilter
    ordering_fields = ["checked_at", "risk_score", "reviewed_at"]
    ordering = ["-checked_at"]
    export_columns = [
        Column("payment_id", "Payment ID", "Ödeme No", 2.4),
        Column("checked_at", "Checked", "Kontrol", 1.5),
        Column("risk_level", "Risk Level", "Risk Seviyesi", 0.9),
        Column("risk_score", "Score", "Skor", 0.6, numeric=True),
        Column("decision", "Decision", "Karar", 0.9),
        Column("alert_status", "Alert Status", "Uyarı Durumu", 1.2),
        Column("amount", "Amount", "Tutar", 1.0, numeric=True),
        Column("currency", "Currency", "Para Birimi", 0.7),
        Column("rules", "Rules", "Kurallar", 2.0),
        Column("reviewed_at", "Reviewed", "İncelenme", 1.5),
    ]
    export_title = ("Fraud Alerts Report", "Dolandırıcılık Uyarıları Raporu")
    export_filename = "fraud-alerts"

    def get_queryset(self) -> QuerySet:
        return services.fraud_alerts_queryset()

    def export_row(self, obj: Any) -> dict[str, Any]:
        row = super().export_row(obj)
        row["rules"] = [h.get("rule") for h in (obj.rule_hits or []) if isinstance(h, dict)]
        return row


@extend_schema(parameters=[FORMAT_PARAM], responses={200: DailySummarySerializer(many=True)},
               summary="Daily summary / Günlük özet")
class DailySummaryReportView(ExportableListView):
    permission_classes = [HasRole(*STAFF_ROLES)]
    serializer_class = DailySummarySerializer
    filterset_class = DailySummaryFilter
    ordering_fields = ["date", "currency", "volume", "payment_count"]
    ordering = ["-date", "currency"]
    queryset = DailySummary.objects.all()
    export_columns = [
        Column("date", "Date", "Tarih", 1.0),
        Column("currency", "Currency", "Para Birimi", 0.8),
        Column("payment_count", "Payments", "Ödemeler", 0.9, numeric=True),
        Column("completed_count", "Completed", "Tamamlanan", 0.9, numeric=True),
        Column("failed_count", "Failed", "Başarısız", 0.9, numeric=True),
        Column("volume", "Volume", "Hacim", 1.2, numeric=True),
        Column("avg_latency_ms", "Avg Latency (ms)", "Ort. Gecikme (ms)", 1.1, numeric=True),
    ]
    export_title = ("Daily Summary", "Günlük Özet")
    export_filename = "daily-summary"


# --------------------------------------------------------------------------------------------------
# Statements / Hesap ekstresi
# --------------------------------------------------------------------------------------------------
STATEMENT_COLUMNS = [
    Column("posted_at", "Posted", "Kayıt Tarihi", 1.4),
    Column("reference", "Reference", "Referans", 2.6),
    Column("description", "Description", "Açıklama", 2.4),
    Column("direction", "Direction", "Yön", 0.8),
    Column("amount", "Amount", "Tutar", 1.0, numeric=True),
    Column("balance_after", "Balance", "Bakiye", 1.1, numeric=True),
]


class StatementView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("account_id", OpenApiTypes.UUID, required=True),
                    OpenApiParameter("date_from", str), OpenApiParameter("date_to", str), FORMAT_PARAM],
        responses={200: StatementSerializer}, summary="Account statement / Hesap ekstresi",
    )
    def get(self, request: Request) -> Response:
        principal = principal_of(request)
        params = request.query_params
        fmt = parse_format(params.get("format"))
        account_id = parse_uuid_param(params.get("account_id"), "account_id")
        if account_id is None:
            raise ValidationError({"account_id": ["This parameter is required."]})
        now = timezone.now()
        date_to = parse_bound(params.get("date_to"), "date_to", end=True) or now
        date_from = parse_bound(params.get("date_from"), "date_from") or (date_to - timedelta(days=30))
        if date_from >= date_to:
            raise ValidationError({"date_from": ["date_from must be before date_to."]})
        known, owner, currency = services.account_owner(account_id)
        # Object-level rule: foreign or unknown accounts → 404 (no existence leak).
        # Nesne düzeyi kural: başkasına ait veya bilinmeyen hesap → 404 (varlık bilgisi sızdırılmaz).
        if not known or (principal.is_customer and str(owner) != str(principal.user_id)):
            raise NotFound("Account")
        statement = services.build_statement(account_id, date_from, date_to, currency)
        if fmt == "json":
            return Response(StatementSerializer(statement).data)
        cur = statement["currency"] or ""
        summary = [
            ("Account / Hesap", f"{account_id} ({cur})"),
            ("Opening balance / Açılış bakiyesi", f"{cell_text(statement['opening_balance'])} {cur}"),
            ("Total debits / Toplam borç", f"{cell_text(statement['total_debits'])} {cur}"),
            ("Total credits / Toplam alacak", f"{cell_text(statement['total_credits'])} {cur}"),
            ("Closing balance / Kapanış bakiyesi", f"{cell_text(statement['closing_balance'])} {cur}"),
        ]
        period = f"{cell_text(date_from)} – {cell_text(date_to)}"
        return export(fmt, title_en="Account Statement", title_tr="Hesap Ekstresi", filename_base="statement",
                      period=period, columns=STATEMENT_COLUMNS, rows=statement["lines"], summary=summary)


# --------------------------------------------------------------------------------------------------
# Event-sourced account state (ADR-0010) / Olay kaynaklı hesap durumu
# --------------------------------------------------------------------------------------------------
def _visible_account(request: Request, account_id: Any) -> None:
    """Customers see only their own accounts; foreign or unknown → 404 (no existence leak).

    Müşteri yalnızca kendi hesaplarını görür; başkasının veya bilinmeyen hesap → 404."""
    principal = principal_of(request)
    known, owner, _currency = services.account_owner(account_id)
    if not known or (principal.is_customer and str(owner) != str(principal.user_id)):
        raise NotFound("Account")


class AccountStateView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("at", str, description="ISO date-time; omitted = now / boş = şimdi")],
        responses={200: AccountStateSerializer},
        summary="Event-sourced account state, optionally as of a point in time / Olay kaynaklı hesap durumu",
    )
    def get(self, request: Request, account_id: Any) -> Response:
        _visible_account(request, account_id)
        at = parse_bound(request.query_params.get("at"), "at")
        replay = event_sourcing.state_at(account_id, at)
        if replay is None:
            raise NotFound("Account")
        s = replay.state
        return Response(AccountStateSerializer({
            "account_id": account_id, "as_of": at, "currency": s.currency, "status": s.status,
            "balance": s.balance, "available": s.available, "reserved": s.reserved, "version": s.version,
            "snapshot_seq": replay.snapshot_seq, "events_replayed": replay.replayed,
            "opened_at": s.opened_at, "last_event_at": s.last_event_at,
        }).data)


class AccountEventsView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("limit", int, description="1–200, default 50")],
        responses={200: AccountEventSerializer(many=True)},
        summary="Account event stream, newest first / Hesap olay akışı, en yeni önce",
    )
    def get(self, request: Request, account_id: Any) -> Response:
        _visible_account(request, account_id)
        try:
            limit = max(1, min(200, int(request.query_params.get("limit", 50))))
        except ValueError as exc:
            raise ValidationError({"limit": ["Must be an integer."]}) from exc
        items = event_sourcing.history(account_id, limit)
        return Response({"items": AccountEventSerializer(items, many=True).data})

