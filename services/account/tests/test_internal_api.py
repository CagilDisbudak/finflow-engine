"""Internal API (``/internal/v1``, ``X-Internal-Token``). / İç API testleri."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from account_helpers import create_account, credit_cmd, reserve_cmd
from django.utils import timezone
from rest_framework.test import APIClient

from accounts import account_numbers
from accounts.services import funds, lifecycle

pytestmark = pytest.mark.django_db

BASE = "/internal/v1"


@pytest.mark.parametrize("path", ["/balances", f"/accounts/{uuid.uuid4()}", "/accounts/by-number/FF00",
                                  "/reservations/expired", "/outbox/stats"])
def test_internal_token_is_required(path: str, client_for) -> None:  # noqa: ANN001
    response = APIClient().get(BASE + path)
    assert response.status_code == 403 and response.json()["error"]["code"] == "PERMISSION_DENIED"
    wrong = APIClient()
    wrong.credentials(HTTP_X_INTERNAL_TOKEN="wrong-token")
    assert wrong.get(BASE + path).status_code == 403
    # an end-user JWT is not an internal credential / son kullanıcı JWT'si iç kimlik bilgisi değildir
    assert client_for().get(BASE + path).status_code == 403


def test_balances_are_paginated(internal_client) -> None:  # noqa: ANN001
    accounts = [create_account(available=f"{i}.00") for i in range(3)]
    funds.reserve_funds(reserve_cmd(accounts[2], "1.50"))
    body = internal_client.get(f"{BASE}/balances", {"page_size": 2}).json()
    assert (body["total"], body["total_pages"], body["page_size"]) == (3, 2, 2)
    assert set(body["items"][0]) == {"account_id", "customer_id", "currency", "available_balance",
                                     "reserved_balance", "status"}
    last = internal_client.get(f"{BASE}/balances", {"page_size": 2, "page": 2}).json()["items"][0]
    assert last["account_id"] == str(accounts[2].id)
    assert (last["available_balance"], last["reserved_balance"]) == ("0.50", "1.50")
    assert internal_client.get(f"{BASE}/balances", {"page_size": 1000}).json()["page_size"] == 1000


def test_account_by_id_and_by_number(internal_client) -> None:  # noqa: ANN001
    account = create_account(account_type="SAVINGS", currency="GBP")
    expected = {"account_id": str(account.id), "customer_id": str(account.customer_id),
                "account_number": account.account_number, "currency": "GBP", "account_type": "SAVINGS",
                "status": "ACTIVE"}
    assert internal_client.get(f"{BASE}/accounts/{account.id}").json() == expected
    assert internal_client.get(f"{BASE}/accounts/by-number/{account.account_number}").json() == expected
    grouped = account_numbers.format_grouped(account.account_number).replace(" ", "%20")
    assert internal_client.get(f"{BASE}/accounts/by-number/{grouped}").json() == expected


def test_internal_not_found(internal_client) -> None:  # noqa: ANN001
    for path in (f"/accounts/{uuid.uuid4()}", "/accounts/not-a-uuid",
                 f"/accounts/by-number/{account_numbers.generate_account_number()}"):
        response = internal_client.get(BASE + path)
        assert response.status_code == 404 and response.json()["error"]["code"] == "NOT_FOUND"


def test_expired_reservations_are_reported_not_released(internal_client) -> None:  # noqa: ANN001
    account = create_account(available="100")
    past = datetime.now(UTC) - timedelta(minutes=1)
    expired = reserve_cmd(account, "10.00", operation_id="op-expired", expires_at=past)
    funds.reserve_funds(expired)
    funds.reserve_funds(reserve_cmd(account, "20.00", operation_id="op-live"))
    funds.reserve_funds(reserve_cmd(account, "5.00", operation_id="op-old-released", expires_at=past))
    from account_helpers import release_cmd

    funds.release_funds(release_cmd("op-old-released"))

    body = internal_client.get(f"{BASE}/reservations/expired").json()
    assert body == {"items": [{
        "operation_id": "op-expired", "payment_id": str(expired.payment_id), "account_id": str(account.id),
        "amount": "10.00", "currency": "USD", "expires_at": body["items"][0]["expires_at"],
    }]}
    assert datetime.fromisoformat(body["items"][0]["expires_at"].replace("Z", "+00:00")) < timezone.now()
    account.refresh_from_db()
    assert account.reserved_balance == 30  # still reserved: never auto-released


def test_outbox_stats(internal_client) -> None:  # noqa: ANN001
    from finflow_common.auth.principal import Principal
    from finflow_common.events.schemas import Role

    lifecycle.create_account(Principal(user_id=uuid.uuid4(), role=Role.CUSTOMER), account_type="CHECKING",
                             currency="USD")
    funds.credit_funds(credit_cmd(create_account(), "1.00"))
    body = internal_client.get(f"{BASE}/outbox/stats").json()
    assert body["service"] == "account-service"
    assert (body["pending"], body["failed"], body["published"]) == (2, 0, 0)  # account.created + audit
    assert body["oldest_pending_age_seconds"] >= 0
