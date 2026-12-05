"""Shared fixtures (pytest-django against the real PostgreSQL test database ``test_account``).

Ortak fikstürler (gerçek PostgreSQL test veritabanı ``test_account`` üzerinde).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable

import pytest
from finflow_common.auth.testing import make_token
from finflow_common.events.schemas import Role
from rest_framework.test import APIClient

INTERNAL_TOKEN = "test-internal-token"


@pytest.fixture()
def client_for() -> Callable[..., APIClient]:
    """``client_for(user_id, role)`` → APIClient with a valid RS256 bearer token."""

    def _make(user_id: uuid.UUID | None = None, role: Role = Role.CUSTOMER,
              email: str | None = "alice.doe@example.test") -> APIClient:
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {make_token(user_id or uuid.uuid4(), role, email=email)}")
        return client

    return _make


@pytest.fixture()
def internal_client() -> APIClient:
    client = APIClient()
    client.credentials(HTTP_X_INTERNAL_TOKEN=INTERNAL_TOKEN)
    return client
