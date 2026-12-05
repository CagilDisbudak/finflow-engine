"""Audit log filters (docs/api.md §1). / Denetim kaydı filtreleri."""

from __future__ import annotations

import django_filters

from audit.models import AuditLog


class AuditLogFilter(django_filters.FilterSet):
    service = django_filters.CharFilter()
    actor_id = django_filters.UUIDFilter()
    action = django_filters.CharFilter()
    resource_type = django_filters.CharFilter()
    resource_id = django_filters.CharFilter()
    outcome = django_filters.ChoiceFilter(choices=AuditLog.Outcome.choices)
    correlation_id = django_filters.CharFilter()
    date_from = django_filters.IsoDateTimeFilter(field_name="occurred_at", lookup_expr="gte")
    date_to = django_filters.IsoDateTimeFilter(field_name="occurred_at", lookup_expr="lte")

    class Meta:
        model = AuditLog
        fields = ("service", "actor_id", "action", "resource_type", "resource_id", "outcome", "correlation_id",
                  "date_from", "date_to")
