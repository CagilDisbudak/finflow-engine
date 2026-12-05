"""Admin settings routes (mounted under ``/api/v1``). / Yönetici ayarları rotaları."""

from __future__ import annotations

from django.urls import path

from admin_settings.api import views

urlpatterns = [
    path("admin/settings", views.AdminSettingListView.as_view(), name="admin-settings"),
    path("admin/settings/<str:key>", views.AdminSettingDetailView.as_view(), name="admin-setting-detail"),
]
