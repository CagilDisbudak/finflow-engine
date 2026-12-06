"""Report serializers – money is always a 2-decimal string. / Rapor serileştiricileri – tutarlar metindir."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from finflow_common.money import format_amount

from projections.models import DailySummary, FraudFact, PaymentFact


@extend_schema_field(OpenApiTypes.STR)
class MoneyField(serializers.Field):
    """Decimal → ``"200.00"`` (never a JSON number). / Decimal → metin (asla JSON sayısı değil)."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("read_only", True)
        super().__init__(**kwargs)

    def to_representation(self, value: Any) -> str | None:
        if value is None:
            return None
        d = value if isinstance(value, Decimal) else Decimal(str(value))
        return format_amount(d) if d == d.quantize(Decimal("0.01")) else f"{d:f}"


class PaymentFactSerializer(serializers.ModelSerializer):
    id = serializers.UUIDField(source="payment_id", read_only=True)
    amount = MoneyField(allow_null=True)

    class Meta:
        model = PaymentFact
        fields = ["id", "payment_id", "payment_type", "status", "amount", "currency", "initiator_id",
                  "source_account_id", "destination_account_id", "description", "original_payment_id",
                  "ledger_reference", "failure_code", "failure_reason", "created_at", "status_changed_at",
                  "completed_at", "failed_at", "processing_latency_ms"]
        read_only_fields = fields


class FraudAlertFactSerializer(serializers.ModelSerializer):
    status = serializers.CharField(source="alert_status", read_only=True, allow_null=True)
    amount = MoneyField(allow_null=True)
    currency = serializers.CharField(read_only=True, allow_null=True)
    customer_id = serializers.UUIDField(read_only=True, allow_null=True)
    anomaly_score = serializers.FloatField(read_only=True, allow_null=True)  # model score, not money
    rule_names = serializers.SerializerMethodField()

    class Meta:
        model = FraudFact
        fields = ["payment_id", "alert_id", "assessment_id", "risk_score", "risk_level", "decision", "status",
                  "anomaly_score", "model_version", "rule_hits", "rule_names", "amount", "currency", "customer_id",
                  "checked_at", "review_decision", "reviewer_id", "review_notes", "reviewed_at"]
        read_only_fields = fields

    def get_rule_names(self, obj: FraudFact) -> list[str]:
        return [str(h.get("rule")) for h in (obj.rule_hits or []) if isinstance(h, dict) and h.get("rule")]


class DailySummarySerializer(serializers.ModelSerializer):
    volume = MoneyField()
    avg_latency_ms = serializers.FloatField(read_only=True, allow_null=True)

    class Meta:
        model = DailySummary
        fields = ["date", "currency", "payment_count", "completed_count", "failed_count", "volume",
                  "avg_latency_ms", "refreshed_at"]
        read_only_fields = fields


# --------------------------------------------------------------------------------------------------
# Response schemas (documentation) / Yanıt şemaları (dokümantasyon)
# --------------------------------------------------------------------------------------------------
class CurrencyAmountSerializer(serializers.Serializer):
    currency = serializers.CharField()
    amount = serializers.CharField()


class RiskDistributionSerializer(serializers.Serializer):
    LOW = serializers.IntegerField()
    MEDIUM = serializers.IntegerField()
    HIGH = serializers.IntegerField()
    CRITICAL = serializers.IntegerField()


class DashboardMetricsSerializer(serializers.Serializer):
    window = serializers.CharField()
    scope = serializers.ChoiceField(choices=["global", "customer"])
    total_volume = CurrencyAmountSerializer(many=True)
    total_transactions = serializers.IntegerField()
    successful_transactions = serializers.IntegerField()
    failed_transactions = serializers.IntegerField()
    pending_transactions = serializers.IntegerField()
    success_rate = serializers.FloatField()
    avg_processing_latency_ms = serializers.FloatField()
    transactions_per_second = serializers.FloatField()
    flagged_transactions = serializers.IntegerField()
    risk_distribution = RiskDistributionSerializer()
    kafka_consumer_lag = serializers.IntegerField(allow_null=True)
    active_sagas = serializers.IntegerField(allow_null=True)
    active_sagas_source = serializers.CharField(allow_null=True)
    generated_at = serializers.DateTimeField()


class TimeseriesItemSerializer(serializers.Serializer):
    bucket_start = serializers.DateTimeField()
    volume = serializers.IntegerField()
    completed = serializers.IntegerField()
    failed = serializers.IntegerField()
    pending = serializers.IntegerField()


class TimeseriesSerializer(serializers.Serializer):
    window = serializers.CharField()
    bucket = serializers.CharField()
    scope = serializers.CharField()
    items = TimeseriesItemSerializer(many=True)


class KafkaLagItemSerializer(serializers.Serializer):
    group = serializers.CharField()
    topic = serializers.CharField()
    lag = serializers.IntegerField()
    partitions = serializers.IntegerField()


class KafkaLagSerializer(serializers.Serializer):
    items = KafkaLagItemSerializer(many=True)
    total_lag = serializers.IntegerField()


class StatementLineSerializer(serializers.Serializer):
    posted_at = serializers.DateTimeField()
    reference = serializers.CharField()
    entry_type = serializers.CharField()
    payment_id = serializers.UUIDField(allow_null=True)
    description = serializers.CharField()
    direction = serializers.CharField()
    amount = MoneyField()
    balance_after = MoneyField()


class StatementSerializer(serializers.Serializer):
    account_id = serializers.UUIDField()
    currency = serializers.CharField(allow_null=True)
    date_from = serializers.DateTimeField()
    date_to = serializers.DateTimeField()
    opening_balance = MoneyField()
    closing_balance = MoneyField()
    total_debits = MoneyField()
    total_credits = MoneyField()
    line_count = serializers.IntegerField()
    lines = StatementLineSerializer(many=True)


class AccountStateSerializer(serializers.Serializer):
    """Event-sourced account state (fold of the account stream). / Olay kaynaklı hesap durumu."""

    account_id = serializers.UUIDField()
    as_of = serializers.DateTimeField(allow_null=True)
    currency = serializers.CharField(allow_null=True)
    status = serializers.CharField(allow_null=True)
    balance = serializers.DecimalField(max_digits=20, decimal_places=4)
    available = serializers.DecimalField(max_digits=20, decimal_places=4)
    reserved = serializers.DecimalField(max_digits=20, decimal_places=4)
    version = serializers.IntegerField()
    snapshot_seq = serializers.IntegerField()
    events_replayed = serializers.IntegerField()
    opened_at = serializers.DateTimeField(allow_null=True)
    last_event_at = serializers.DateTimeField(allow_null=True)


class AccountEventSerializer(serializers.Serializer):
    seq = serializers.IntegerField()
    kind = serializers.CharField()
    amount = serializers.DecimalField(max_digits=20, decimal_places=4)
    currency = serializers.CharField(allow_null=True)
    status = serializers.CharField(allow_null=True)
    reason = serializers.CharField(allow_null=True)
    source_event_type = serializers.CharField()
    source_event_id = serializers.UUIDField()
    payment_id = serializers.UUIDField(allow_null=True)
    occurred_at = serializers.DateTimeField()
