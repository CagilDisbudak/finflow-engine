"""FastAPI dependencies for gateway-owned endpoints. / Gateway uç noktaları için FastAPI bağımlılıkları."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import Request
from finflow_common.auth.principal import Principal
from finflow_common.errors import ApiError, ErrorCode, PermissionDenied
from finflow_common.events.schemas import Role

STAFF_HEALTH_ROLES = (Role.OPERATOR, Role.AUDITOR, Role.ADMIN)


def get_runtime(request: Request) -> Any:
    """Return the :class:`gateway_service.runtime.GatewayRuntime` built in the lifespan."""
    return request.app.state.runtime


def current_principal(request: Request) -> Principal:
    """Principal verified by the guard middleware. / Koruma ara katmanının doğruladığı kullanıcı."""
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise ApiError(ErrorCode.AUTHENTICATION_REQUIRED, "Authentication credentials were not provided")
    return principal  # type: ignore[no-any-return]


def require_roles(*roles: Role) -> Callable[[Request], Principal]:
    def _dep(request: Request) -> Principal:
        principal = current_principal(request)
        if not principal.has_role(*roles):
            raise PermissionDenied()
        return principal

    return _dep
