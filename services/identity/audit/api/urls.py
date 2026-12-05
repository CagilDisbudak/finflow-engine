"""Audit routes (mounted under ``/api/v1``). / Denetim rotaları."""

from __future__ import annotations

from django.urls import path

from audit.api import views

urlpatterns = [
    path("audit/logs", views.AuditLogListView.as_view(), name="audit-logs"),
    path("audit/logs/<uuid:audit_id>", views.AuditLogDetailView.as_view(), name="audit-log-detail"),
]
