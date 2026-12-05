"""Request metadata helpers (client IP behind the gateway). / İstek meta verisi (gateway arkasında istemci IP'si).

Security: only the right-most ``NUM_PROXIES`` hop of ``X-Forwarded-For`` is trusted (the value appended by
our own gateway); client-supplied entries further left are ignored, so the IP cannot be spoofed via headers.
Güvenlik: ``X-Forwarded-For`` içinde yalnızca kendi gateway'imizin eklediği değer güvenilirdir.
"""

from __future__ import annotations

import ipaddress
from typing import Any

from rest_framework.settings import api_settings


def client_ip(request: Any) -> str | None:
    meta = getattr(request, "META", {})
    remote = meta.get("REMOTE_ADDR")
    xff = meta.get("HTTP_X_FORWARDED_FOR")
    num_proxies = api_settings.NUM_PROXIES or 0
    candidate = remote
    if xff and num_proxies > 0:
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            candidate = hops[-min(num_proxies, len(hops))]
    try:
        return str(ipaddress.ip_address((candidate or "").strip()))
    except ValueError:
        return None
