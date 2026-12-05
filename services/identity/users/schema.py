"""drf-spectacular extension describing finflow_common's bearer authentication.

finflow_common bearer kimlik doğrulamasını OpenAPI'de tanımlayan drf-spectacular eklentisi.
"""

from __future__ import annotations

from typing import Any

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class JWTPrincipalAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "finflow_common.drf_support.JWTPrincipalAuthentication"
    name = "bearerAuth"

    def get_security_definition(self, auto_schema: Any) -> dict[str, Any]:
        return {"type": "http", "scheme": "bearer", "bearerFormat": "JWT (RS256)"}
