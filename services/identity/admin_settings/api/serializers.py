"""Admin settings serializers. / Yönetici ayarları serileştiricileri."""

from __future__ import annotations

import json
from typing import Any

from rest_framework import serializers

from admin_settings.models import AdminSetting

MAX_VALUE_BYTES = 16 * 1024


class AdminSettingSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdminSetting
        fields = ("key", "value", "description", "updated_at", "updated_by")
        read_only_fields = fields


class AdminSettingWriteSerializer(serializers.Serializer):
    value = serializers.JSONField()
    description = serializers.CharField(max_length=500, required=False, allow_blank=True)

    def validate_value(self, value: Any) -> Any:
        if value is None:
            raise serializers.ValidationError("This field may not be null.")
        if len(json.dumps(value)) > MAX_VALUE_BYTES:
            raise serializers.ValidationError(f"Value must be at most {MAX_VALUE_BYTES} bytes of JSON.")
        return value


class AdminSettingListSerializer(serializers.Serializer):
    items = AdminSettingSerializer(many=True)
