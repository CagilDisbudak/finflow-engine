"""Health, readiness and internal endpoints. / Sağlık, hazırlık ve iç uç noktalar."""

from __future__ import annotations

from django.conf import settings
from drf_spectacular.utils import extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from finflow_common.drf_support import InternalTokenPermission, db_check, make_ready_view
from finflow_common.outbox.django_app.services import outbox_stats


def redis_check() -> None:
    import redis

    client = redis.Redis.from_url(settings.REDIS_URL, socket_timeout=1.0, socket_connect_timeout=1.0)
    try:
        client.ping()
    finally:
        client.close()


ready_view = make_ready_view({"database": db_check, "redis": redis_check})


class InternalOutboxStatsView(APIView):
    """``GET /internal/v1/outbox/stats`` (``X-Internal-Token``; never routed by the gateway)."""

    authentication_classes: list = []
    permission_classes = [InternalTokenPermission]

    @extend_schema(exclude=True)
    def get(self, request: Request) -> Response:
        return Response(outbox_stats(settings.SERVICE_NAME))
