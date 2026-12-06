"""DRF serializers. Amounts are rendered as strings (``"1000.00"``), never as JSON numbers.

DRF serileştiricileri. Tutarlar metin olarak döner (``"1000.00"``), asla JSON sayısı olarak dönmez.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema_field
from finflow_common.money import MoneyError, format_amount, validate_currency
from rest_framework import serializers

from accounts.account_numbers import format_grouped
from accounts.models import Account, BalanceMovement


@extend_schema_field({"type": "string", "format": "decimal", "example": "1000.00"})
class MoneyField(serializers.Field):
    """Read-only Decimal → canonical string. / Decimal → standart metin."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("read_only", True)
        super().__init__(**kwargs)

    def to_representation(self, value: Decimal) -> str:
        return format_amount(Decimal(value))


@extend_schema_field({"type": "string", "example": "FF83 1234 5678 9012 3456"})
class GroupedAccountNumberField(serializers.Field):
    """Account number displayed in groups of four. / Dörtlü gruplar halinde hesap numarası."""

    def __init__(self, **kwargs: Any) -> None:
        kwargs.setdefault("read_only", True)
        super().__init__(**kwargs)

    def to_representation(self, value: str) -> str:
        return format_grouped(value)


class AccountSerializer(serializers.ModelSerializer):
    account_number = GroupedAccountNumberField()
    available_balance = MoneyField()
    reserved_balance = MoneyField()
    overdraft_limit = MoneyField()

    class Meta:
        model = Account
        fields = [
            "id", "customer_id", "account_number", "account_type", "currency", "available_balance",
            "reserved_balance", "overdraft_limit", "status", "nickname", "tenant", "created_at", "updated_at",
            "closed_at",
        ]
        read_only_fields = fields


class AccountCreateSerializer(serializers.Serializer):
    account_type = serializers.ChoiceField(choices=Account.Type.choices, default=Account.Type.CHECKING)
    currency = serializers.CharField(max_length=8)
    nickname = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    tenant = serializers.CharField(max_length=32, required=False)

    def validate_tenant(self, value: str) -> str:
        from django.conf import settings

        if value not in settings.TENANTS:
            raise serializers.ValidationError(f"Unknown tenant; one of {', '.join(settings.TENANTS)}")
        return value

    def validate_currency(self, value: str) -> str:
        try:
            return validate_currency(value)
        except MoneyError as exc:
            raise serializers.ValidationError(str(exc)) from exc

    def validate_nickname(self, value: str) -> str:
        return value.strip()


class StatusChangeSerializer(serializers.Serializer):
    reason = serializers.CharField(max_length=500, required=False, allow_blank=True, allow_null=True)


class BalanceSerializer(serializers.Serializer):
    account_id = serializers.UUIDField(source="id")
    currency = serializers.CharField()
    available_balance = MoneyField()
    reserved_balance = MoneyField()
    total_balance = MoneyField()
    as_of = serializers.SerializerMethodField()

    @extend_schema_field(OpenApiTypes.DATETIME)
    def get_as_of(self, obj: Account) -> str:
        return self.context["as_of"].isoformat()


class MovementSerializer(serializers.ModelSerializer):
    account_id = serializers.UUIDField()
    available_delta = MoneyField()
    reserved_delta = MoneyField()
    available_after = MoneyField()
    reserved_after = MoneyField()

    class Meta:
        model = BalanceMovement
        fields = [
            "id", "account_id", "payment_id", "operation_id", "movement_type", "available_delta", "reserved_delta",
            "available_after", "reserved_after", "created_at",
        ]
        read_only_fields = fields


class LookupQuerySerializer(serializers.Serializer):
    account_number = serializers.CharField(max_length=64)


class LookupSerializer(serializers.ModelSerializer):
    """Beneficiary view: no balances, no owner id. / Alıcı görünümü: bakiye ve sahip kimliği yok."""

    account_id = serializers.UUIDField(source="id")

    class Meta:
        model = Account
        fields = ["account_id", "account_type", "currency", "holder_initials", "status"]
        read_only_fields = fields


# ------------------------------------------------------------------------------------------ internal
class InternalBalanceSerializer(serializers.ModelSerializer):
    account_id = serializers.UUIDField(source="id")
    available_balance = MoneyField()
    reserved_balance = MoneyField()

    class Meta:
        model = Account
        fields = ["account_id", "customer_id", "currency", "available_balance", "reserved_balance", "status"]
        read_only_fields = fields


class InternalAccountSerializer(serializers.ModelSerializer):
    """Account number without spaces (machine form). / Boşluksuz hesap numarası."""

    account_id = serializers.UUIDField(source="id")

    class Meta:
        model = Account
        fields = ["account_id", "customer_id", "account_number", "currency", "account_type", "status"]
        read_only_fields = fields


class ExpiredReservationSerializer(serializers.Serializer):
    operation_id = serializers.CharField()
    payment_id = serializers.UUIDField()
    account_id = serializers.UUIDField()
    amount = MoneyField()
    currency = serializers.CharField()
    expires_at = serializers.DateTimeField()
