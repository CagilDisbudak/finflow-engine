"""Project-level endpoints: JWKS, probes, internal outbox stats, JSON error handlers.

Proje düzeyi uç noktalar: JWKS, sağlık yoklamaları, dahili outbox istatistikleri, JSON hata işleyicileri.
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from drf_spectacular.utils import OpenApiResponse, extend_schema
from finflow_common.drf_support import InternalTokenPermission, db_check, make_ready_view
from finflow_common.errors import error_body
from finflow_common.outbox.django_app.services import outbox_stats
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from users.keys import get_key_material, jwks_document


class JWKSView(APIView):
    """Public signing key(s) as a JWK Set. / Açık imzalama anahtar(lar)ı (JWK Set)."""

    authentication_classes: list[Any] = []
    permission_classes = [AllowAny]

    @extend_schema(responses={200: OpenApiResponse(description="JWK Set {keys: [{kty, n, e, kid, alg, use}]}")},
                   tags=["jwks"], auth=[])
    def get(self, request: Request) -> Response:
        response = Response(jwks_document())
        response["Cache-Control"] = "public, max-age=300"
        return response


class OutboxStatsView(APIView):
    """``/internal/v1/outbox/stats`` for the gateway's system view (``X-Internal-Token``)."""

    authentication_classes: list[Any] = []
    permission_classes = [InternalTokenPermission]

    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        return Response(outbox_stats(settings.SERVICE_NAME))


def _redis_check() -> None:
    if settings.REDIS_URL:
        from django.core.cache import cache

        cache.set("identity:health", "1", timeout=5)


def _signing_key_check() -> None:
    get_key_material()


ready_view = make_ready_view({"database": db_check, "redis": _redis_check, "signing_key": _signing_key_check})


def not_found(request: HttpRequest, exception: Exception | None = None) -> JsonResponse:
    return JsonResponse(error_body("NOT_FOUND", "Resource not found"), status=404)


def server_error(request: HttpRequest) -> JsonResponse:
    return JsonResponse(error_body("INTERNAL_ERROR", "An unexpected error occurred"), status=500)
