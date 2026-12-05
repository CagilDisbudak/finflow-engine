"""Audit log API (AUDITOR, ADMIN) – read only, newest first. / Denetim kaydı API'si – salt okunur, en yeni önce."""

from __future__ import annotations

import uuid
from typing import Any

from drf_spectacular.utils import extend_schema
from finflow_common.drf_support import HasRole, IsAuthenticatedPrincipal
from finflow_common.events.schemas import Role
from rest_framework import generics
from rest_framework.request import Request
from rest_framework.response import Response

from audit.api.filters import AuditLogFilter
from audit.api.serializers import AuditLogSerializer
from audit.models import AuditLog
from users.permissions import CurrentRoleConfirmed

AUDIT_PERMISSIONS = [IsAuthenticatedPrincipal, HasRole(Role.AUDITOR, Role.ADMIN), CurrentRoleConfirmed]


class AuditLogListView(generics.ListAPIView):
    permission_classes = AUDIT_PERMISSIONS
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.all()
    filterset_class = AuditLogFilter
    search_fields = ("action", "service", "resource_type", "resource_id", "actor_role", "correlation_id")
    ordering_fields = ("occurred_at",)
    ordering = ("-occurred_at", "id")

    @extend_schema(tags=["audit"])
    def get(self, request: Request, *args: Any, **kwargs: Any) -> Response:
        return super().get(request, *args, **kwargs)


class AuditLogDetailView(generics.GenericAPIView):
    permission_classes = AUDIT_PERMISSIONS
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.all()

    @extend_schema(tags=["audit"])
    def get(self, request: Request, audit_id: uuid.UUID) -> Response:
        return Response(AuditLogSerializer(generics.get_object_or_404(AuditLog, pk=audit_id)).data)
