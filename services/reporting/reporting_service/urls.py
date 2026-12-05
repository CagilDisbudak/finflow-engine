"""URL configuration. Public API under ``/api/v1`` (same path the gateway exposes).

URL yapılandırması. Genel API ``/api/v1`` altında (gateway ile aynı yol).
"""

from django.urls import include, path
from drf_spectacular.views import SpectacularJSONAPIView, SpectacularSwaggerView

from finflow_common.drf_support import live_view, metrics_view

import reporting_service.schema  # noqa: F401 - registers the OpenAPI auth extension
from reporting_service.views import InternalOutboxStatsView, ready_view

api_v1 = [
    path("", include("reports.urls")),
    path("", include("reconciliation.urls")),
    path("", include("events.urls")),
]

urlpatterns = [
    path("api/v1/", include(api_v1)),
    path("internal/v1/outbox/stats", InternalOutboxStatsView.as_view(), name="internal-outbox-stats"),
    path("health/live", live_view, name="health-live"),
    path("health/ready", ready_view, name="health-ready"),
    path("metrics", metrics_view, name="metrics"),
    path("openapi.json", SpectacularJSONAPIView.as_view(), name="openapi"),
    path("docs", SpectacularSwaggerView.as_view(url_name="openapi"), name="docs"),
]
