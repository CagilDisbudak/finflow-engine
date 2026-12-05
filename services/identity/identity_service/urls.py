"""Root URL configuration. / Kök URL yapılandırması.

Public API under ``/api/v1`` (routed by the gateway); JWKS, probes, metrics and OpenAPI at the root.
"""

from __future__ import annotations

from django.urls import include, path
from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView
from finflow_common.drf_support import live_view, metrics_view

from identity_service import views

urlpatterns = [
    path("api/v1/", include("users.api.urls")),
    path("api/v1/", include("audit.api.urls")),
    path("api/v1/", include("admin_settings.api.urls")),
    path(".well-known/jwks.json", views.JWKSView.as_view(), name="jwks"),
    path("internal/v1/outbox/stats", views.OutboxStatsView.as_view(), name="internal-outbox-stats"),
    path("health/live", live_view, name="health-live"),
    path("health/ready", views.ready_view, name="health-ready"),
    path("metrics", metrics_view, name="metrics"),
    path("openapi.json", SpectacularJSONAPIView.as_view(), name="openapi"),
    path("docs", SpectacularSwaggerView.as_view(url_name="openapi"), name="docs"),
]

handler404 = "identity_service.views.not_found"
handler500 = "identity_service.views.server_error"
