"""Auth endpoint throttling (DRF scoped rates, configurable, fail-open on cache outages).

Kimlik doğrulama uç noktaları için hız sınırlama (yapılandırılabilir; önbellek kesintisinde açık kalır).
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from finflow_common.logging import get_logger
from rest_framework.throttling import ScopedRateThrottle

log = get_logger(__name__)


class AuthScopedRateThrottle(ScopedRateThrottle):
    """Per-IP throttle for ``throttle_scope`` views.

    A Redis outage must not turn login into a 500: the throttle fails open (lockout still protects accounts).
    Redis kesintisi girişi 500'e çevirmemeli: hesap kilitleme koruması devam eder.
    """

    def allow_request(self, request: Any, view: Any) -> bool:
        if not getattr(settings, "THROTTLE_ENABLED", True):
            return True
        try:
            return super().allow_request(request, view)
        except Exception as exc:
            log.warning("throttle_cache_unavailable", error=exc.__class__.__name__)
            return True
