"""Audit log serializers. / Denetim kaydı serileştiricileri."""

from __future__ import annotations

from rest_framework import serializers

from audit.models import AuditLog


class AuditLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditLog
        fields = ("id", "occurred_at", "service", "actor_id", "actor_role", "action", "resource_type",
                  "resource_id", "outcome", "ip", "correlation_id", "details", "event_id", "producer",
                  "recorded_at")
        read_only_fields = fields
