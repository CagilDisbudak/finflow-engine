"""drf-spectacular extension describing the bearer JWT scheme. / Bearer JWT şeması açıklaması."""

from __future__ import annotations

from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class JWTPrincipalAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "finflow_common.drf_support.JWTPrincipalAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema: Any) -> dict[str, str]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}
