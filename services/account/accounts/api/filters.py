"""Query filters for account and movement lists. / Hesap ve hareket listeleri için filtreler."""

from __future__ import annotations

import uuid

import django_filters
from django.db.models import Q, QuerySet

from accounts.account_numbers import normalize
from accounts.models import Account, BalanceMovement


class AccountFilter(django_filters.FilterSet):
    customer_id = django_filters.UUIDFilter(field_name="customer_id")
    account_type = django_filters.ChoiceFilter(choices=Account.Type.choices)
    currency = django_filters.CharFilter(method="filter_currency")
    status = django_filters.ChoiceFilter(choices=Account.Status.choices)
    search = django_filters.CharFilter(method="filter_search")
    date_from = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    date_to = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="lte")

    class Meta:
        model = Account
        fields: list[str] = []

    def filter_currency(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        return queryset.filter(currency=value.strip().upper())

    def filter_search(self, queryset: QuerySet, name: str, value: str) -> QuerySet:
        """Match nickname, (partial) account number or exact id. / Takma ad, hesap numarası veya kimlik."""
        term = value.strip()
        if not term:
            return queryset
        condition = Q(nickname__icontains=term)
        compact = normalize(term)
        if compact:
            condition |= Q(account_number__icontains=compact)
        try:
            condition |= Q(pk=uuid.UUID(term))
        except ValueError:
            pass
        return queryset.filter(condition)


class MovementFilter(django_filters.FilterSet):
    movement_type = django_filters.ChoiceFilter(choices=BalanceMovement.Type.choices)
    payment_id = django_filters.UUIDFilter(field_name="payment_id")
    operation_id = django_filters.CharFilter(field_name="operation_id")
    date_from = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="gte")
    date_to = django_filters.IsoDateTimeFilter(field_name="created_at", lookup_expr="lte")

    class Meta:
        model = BalanceMovement
        fields: list[str] = []
