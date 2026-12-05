"""Shared django-filter building blocks. / Ortak django-filter yapı taşları."""

from __future__ import annotations

import django_filters
from django.db.models import QuerySet
from rest_framework.exceptions import ValidationError

from reporting_service.api_utils import parse_bound


class DateRangeFilterSet(django_filters.FilterSet):
    """``date_from`` / ``date_to`` (ISO date or datetime) on ``date_field``; ``date_to`` dates are inclusive.

    ``date_field`` üzerinde ``date_from`` / ``date_to``; yalnızca tarih verilen ``date_to`` gün sonuna kadardır.
    """

    date_field = "created_at"

    date_from = django_filters.CharFilter(method="filter_date_from", label="date_from (ISO-8601)")
    date_to = django_filters.CharFilter(method="filter_date_to", label="date_to (ISO-8601, inclusive)")

    def filter_date_from(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        bound = parse_bound(value, "date_from")
        return queryset.filter(**{f"{self.date_field}__gte": bound}) if bound else queryset

    def filter_date_to(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        bound = parse_bound(value, "date_to", end=True)
        return queryset.filter(**{f"{self.date_field}__lt": bound}) if bound else queryset


def split_choices(value: str, allowed: set[str] | frozenset[str], field: str) -> list[str]:
    """``"FAILED,CANCELLED"`` → validated list. / Virgülle ayrılmış değerleri doğrular."""
    items = [v.strip().upper() for v in value.split(",") if v.strip()]
    bad = [v for v in items if v not in allowed]
    if bad:
        raise ValidationError({field: [f"Invalid value(s): {', '.join(bad)}"]})
    return items
