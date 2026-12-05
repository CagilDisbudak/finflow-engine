"""Authenticated principal. / Kimliği doğrulanmış kullanıcı."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from finflow_common.events.schemas import Role

STAFF_ROLES: frozenset[Role] = frozenset({Role.OPERATOR, Role.FRAUD_ANALYST, Role.AUDITOR, Role.ADMIN})


@dataclass(frozen=True)
class Principal:
    user_id: uuid.UUID
    role: Role
    email: str | None = None
    token_id: str | None = None

    @property
    def is_customer(self) -> bool:
        return self.role is Role.CUSTOMER

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES

    def has_role(self, *roles: Role | str) -> bool:
        return self.role in {Role(r) for r in roles}

    def can_access_customer(self, customer_id: uuid.UUID | str | None, *staff_roles: Role) -> bool:
        """Object-level rule: customers see only their own data; listed staff roles see everything.

        Nesne düzeyi kural: müşteri yalnızca kendi verisini görür.
        """
        if self.is_customer:
            return customer_id is not None and str(customer_id) == str(self.user_id)
        allowed = set(staff_roles) if staff_roles else set(STAFF_ROLES)
        return self.role in allowed
