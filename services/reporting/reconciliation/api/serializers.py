"""Reconciliation API serializers. / Mutabakat API serileştiricileri."""

from __future__ import annotations

from rest_framework import serializers

from reconciliation.models import Discrepancy, ReconciliationReport


class DiscrepancySerializer(serializers.ModelSerializer):
    report_id = serializers.UUIDField(read_only=True)
    check = serializers.CharField(source="check_name", read_only=True)

    class Meta:
        model = Discrepancy
        fields = ["id", "report_id", "check", "severity", "resource_type", "resource_id", "expected", "actual",
                  "message", "details", "status", "reviewer_id", "notes", "created_at", "reviewed_at"]
        read_only_fields = fields


class ReconciliationReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = ReconciliationReport
        fields = ["id", "status", "trigger", "triggered_by", "started_at", "finished_at", "duration_ms",
                  "discrepancy_count", "checks"]
        read_only_fields = fields


class ReconciliationReportDetailSerializer(ReconciliationReportSerializer):
    discrepancies = DiscrepancySerializer(many=True, read_only=True)

    class Meta(ReconciliationReportSerializer.Meta):
        fields = [*ReconciliationReportSerializer.Meta.fields, "discrepancies"]
        read_only_fields = fields


class DiscrepancyReviewSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=[Discrepancy.Status.ACKNOWLEDGED, Discrepancy.Status.RESOLVED])
    notes = serializers.CharField(max_length=2000, trim_whitespace=True, allow_blank=False)
