"""OpenAPI (drf-spectacular) extensions. / OpenAPI eklentileri.

* Documents ``JWTPrincipalAuthentication`` as an HTTP bearer (JWT) scheme.
* Publishes only ``/api/v1/*`` paths: internal endpoints are never routed by the gateway and must not
  appear in the aggregated documentation. / İç uç noktalar belgeye dahil edilmez.
"""

from __future__ import annotations

from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class JWTPrincipalAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "finflow_common.drf_support.JWTPrincipalAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema: Any) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}


def public_paths_only(endpoints: list[tuple], **_: Any) -> list[tuple]:
    """drf-spectacular preprocessing hook. / Yalnızca genel API yollarını bırakır."""
    return [endpoint for endpoint in endpoints if endpoint[0].startswith("/api/v1/")]
