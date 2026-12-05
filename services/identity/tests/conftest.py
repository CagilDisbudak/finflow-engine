"""Shared fixtures (real PostgreSQL via pytest-django). / Ortak test fikstürleri (gerçek PostgreSQL)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from django.core.cache import cache
from rest_framework.test import APIClient

from tests.helpers import STRONG_PASSWORD
from users.models import CustomerProfile, User, UserRole
from users.tokens import issue_token_pair


@pytest.fixture(autouse=True)
def _clear_cache() -> Any:
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def make_user(db: Any) -> Callable[..., User]:
    def _make(role: str = UserRole.CUSTOMER, *, email: str | None = None, password: str = STRONG_PASSWORD,
              is_active: bool = True, **extra: Any) -> User:
        user = User.objects.create_user(
            email=email or f"{role.lower()}-{uuid.uuid4().hex[:8]}@example.test",
            password=password,
            first_name=extra.pop("first_name", "Test"),
            last_name=extra.pop("last_name", role.title()),
            role=role,
            is_active=is_active,
            **extra,
        )
        if role == UserRole.CUSTOMER:
            CustomerProfile.objects.create(user=user)
        return user

    return _make


@pytest.fixture
def client_for(make_user: Callable[..., User]) -> Callable[..., tuple[APIClient, User]]:
    """``client, user = client_for("ADMIN")`` → APIClient authenticated with a real identity token."""

    def _client(role: str = UserRole.CUSTOMER, **kwargs: Any) -> tuple[APIClient, User]:
        user = make_user(role, **kwargs)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {issue_token_pair(user)['access']}")
        return client, user

    return _client
