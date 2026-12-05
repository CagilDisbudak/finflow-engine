"""DRF exception handler: finflow_common's standard body + the HTTP headers it drops.

DRF hata işleyicisi: finflow_common standart gövdesi + onun düşürdüğü HTTP başlıkları.

``finflow_common.drf_support.finflow_exception_handler`` builds a fresh ``Response`` and therefore loses
``WWW-Authenticate`` (RFC 7235: required on 401) and ``Retry-After`` (throttling). Local workaround until
the shared handler copies them. / Paylaşılan işleyici bu başlıkları kopyalayana kadar yerel geçici çözüm.
"""

from __future__ import annotations

import math
from typing import Any

from finflow_common.drf_support import finflow_exception_handler
from rest_framework.response import Response

BEARER_CHALLENGE = 'Bearer realm="finflow"'


def exception_handler(exc: Exception, context: dict[str, Any]) -> Response | None:
    response = finflow_exception_handler(exc, context)
    if response is None:
        return None
    if response.status_code == 401:
        response["WWW-Authenticate"] = getattr(exc, "auth_header", None) or BEARER_CHALLENGE
    wait = getattr(exc, "wait", None)
    if wait:
        response["Retry-After"] = str(math.ceil(wait))
    return response
