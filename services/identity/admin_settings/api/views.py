"""Admin settings API (ADMIN only). / Yönetici ayarları API'si (yalnızca ADMIN)."""

from __future__ import annotations

import re

from drf_spectacular.utils import extend_schema
from finflow_common.drf_support import principal_of
from finflow_common.errors import ApiError, ErrorCode
from rest_framework import generics, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from admin_settings.api.serializers import (
    AdminSettingListSerializer,
    AdminSettingSerializer,
    AdminSettingWriteSerializer,
)
from admin_settings.models import SETTING_KEY_PATTERN, AdminSetting
from admin_settings.services import upsert_setting
from identity_service.request_meta import client_ip
from users.api.views import ADMIN_PERMISSIONS


def _validated_key(key: str) -> str:
    if not re.fullmatch(SETTING_KEY_PATTERN, key):
        raise ApiError(ErrorCode.VALIDATION_ERROR, "Invalid setting key",
                       details={"errors": {"key": ["1-100 chars: lower-case letters, digits, '_', '.', '-'"]}})
    return key


class AdminSettingListView(APIView):
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses={200: AdminSettingListSerializer}, tags=["admin-settings"],
                   operation_id="admin_settings_list")
    def get(self, request: Request) -> Response:
        return Response({"items": AdminSettingSerializer(AdminSetting.objects.order_by("key"), many=True).data})


class AdminSettingDetailView(APIView):
    permission_classes = ADMIN_PERMISSIONS

    @extend_schema(responses={200: AdminSettingSerializer}, tags=["admin-settings"])
    def get(self, request: Request, key: str) -> Response:
        setting = generics.get_object_or_404(AdminSetting, pk=_validated_key(key))
        return Response(AdminSettingSerializer(setting).data)

    @extend_schema(request=AdminSettingWriteSerializer, responses={200: AdminSettingSerializer,
                                                                   201: AdminSettingSerializer},
                   tags=["admin-settings"])
    def put(self, request: Request, key: str) -> Response:
        serializer = AdminSettingWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        setting, created = upsert_setting(principal_of(request), _validated_key(key), data["value"],
                                          data.get("description"), ip=client_ip(request))
        return Response(AdminSettingSerializer(setting).data,
                        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
