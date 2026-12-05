"""Failure-injection middleware for the Django API (demo environment only).

Django API için hata enjeksiyonu ara katmanı (yalnızca demo ortamı). Mirrors what
``finflow_common.fastapi_support.install_common`` does for FastAPI services: ``unavailable`` → 503 for
public routes, ``delay_ms`` → the response is delayed after the work has been done.
FastAPI servislerindeki davranışın aynısıdır: ``unavailable`` → 503, ``delay_ms`` → gecikmeli yanıt.
"""

from __future__ import annotations

import time
from functools import lru_cache
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from finflow_common.chaos import Chaos
from finflow_common.errors import error_body


@lru_cache(maxsize=1)
def api_chaos() -> Chaos:
    return Chaos("account", settings.REDIS_URL)


def _exempt(path: str) -> bool:
    return path.startswith("/health") or path == "/metrics" or path.startswith("/internal")


class ChaosMiddleware:
    def __init__(self, get_response: Any) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        chaos = api_chaos()
        if not chaos.enabled or _exempt(request.path):
            return self.get_response(request)
        if chaos.active("unavailable"):
            return JsonResponse(error_body("SERVICE_UNAVAILABLE", "account-service is unavailable (simulated)"),
                                status=503)
        response = self.get_response(request)
        delay = chaos.value("delay_ms")
        if delay:
            try:
                time.sleep(min(int(delay), 60_000) / 1000)
            except ValueError:
                pass
        return response
