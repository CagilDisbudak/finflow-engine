"""URL routes: public API, internal API, probes, metrics and OpenAPI. / URL yönlendirmeleri."""

from typing import Any

from django.http import HttpRequest, JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularJSONAPIView
from finflow_common.drf_support import db_check, live_view, make_ready_view, metrics_view
from finflow_common.errors import error_body

urlpatterns = [
    path("api/v1/", include("accounts.api.urls")),
    path("internal/v1/", include("accounts.api.internal_urls")),
    path("health/live", live_view, name="health-live"),
    path("health/ready", make_ready_view({"database": db_check}), name="health-ready"),
    path("metrics", metrics_view, name="metrics"),
    path("openapi.json", SpectacularJSONAPIView.as_view(), name="openapi"),
]


def json_not_found(request: HttpRequest, exception: Any = None) -> JsonResponse:
    """Unknown routes use the standard error body too. / Bilinmeyen yollar da standart hata gövdesini döner."""
    return JsonResponse(error_body("NOT_FOUND", "Resource not found"), status=404)


def json_server_error(request: HttpRequest) -> JsonResponse:
    return JsonResponse(error_body("INTERNAL_ERROR", "An unexpected error occurred"), status=500)


handler404 = json_not_found
handler500 = json_server_error
