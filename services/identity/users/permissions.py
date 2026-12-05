"""Extra DRF permissions for identity's privileged endpoints.

Kimlik servisinin ayrıcalıklı uç noktaları için ek DRF izinleri.
"""

from __future__ import annotations

from typing import Any

from finflow_common.drf_support import PrincipalUser
from rest_framework.permissions import BasePermission


class CurrentRoleConfirmed(BasePermission):
    """Defence in depth: the token's role must still match an *active* user in the database.

    Derinlemesine savunma: token'daki rol, veritabanındaki aktif kullanıcının rolüyle eşleşmelidir. A demoted or
    deactivated administrator loses access to user/settings/audit administration immediately, not after the
    access token expires.
    """

    message = "Your account is inactive or its role has changed; please sign in again"

    def has_permission(self, request: Any, view: Any) -> bool:
        from users.models import User

        user = getattr(request, "user", None)
        if not isinstance(user, PrincipalUser):
            return False
        return User.objects.filter(pk=user.id, is_active=True, role=str(user.role)).exists()
