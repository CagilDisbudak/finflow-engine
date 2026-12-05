"""Failure injection middleware (demo only, ``CHAOS_ENABLED=true``).

Hata enjeksiyonu ara katmanı (yalnızca demo, ``CHAOS_ENABLED=true``).

Faults honoured by the API: ``delay_ms`` (slow responses) and ``unavailable`` (503). Health probes,
metrics and the JWKS document are exempt so that a simulated identity outage does not invalidate every
other service's token verification. / Sağlık, metrik ve JWKS uç noktaları muaftır.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from finflow_common.chaos import Chaos
from finflow_common.errors import error_body

EXEMPT_PREFIXES = ("/health", "/metrics", "/.well-known/")


@lru_cache(maxsize=1)
def get_api_chaos() -> Chaos:
    return Chaos(settings.CHAOS_SERVICE_NAME, settings.REDIS_URL or None)


class ChaosMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> Any:
        chaos = get_api_chaos()
        if chaos.enabled and not request.path.startswith(EXEMPT_PREFIXES):
            chaos.delay("delay_ms")
            if chaos.active("unavailable"):
                return JsonResponse(error_body("SERVICE_UNAVAILABLE", "Identity service temporarily unavailable"),
                                    status=503)
        return self.get_response(request)
