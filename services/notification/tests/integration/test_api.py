"""Notification API: ownership, read marking, unread count, auth. / Bildirim API'si: sahiplik ve yetki."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from finflow_common.chaos import Chaos
from finflow_common.events.schemas import Role
from notification_service.consumers import NotificationConsumers
from notification_service.db import SessionLocal, messaging
from notification_service.main import create_app
from tests.conftest import FakeRedis, auth
from tests.integration.helpers import notification_requested

pytestmark = pytest.mark.usefixtures("db")

BASE = "/api/v1/notifications"


@pytest.fixture(scope="module")
def client():
    with TestClient(create_app()) as c:
        yield c


def _seed(customer: uuid.UUID, n: int = 1, template: str = "PAYMENT_COMPLETED",
          channels: list[str] | None = None) -> None:
    consumers = NotificationConsumers(SessionLocal, messaging, chaos=Chaos("notification", client=FakeRedis()))
    for _ in range(n):
        consumers.handle_notification_requested(notification_requested(customer, template, channels=channels))


def test_requires_authentication(client):
    r = client.get(BASE)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    assert client.get(BASE, headers={"Authorization": "Bearer nope"}).status_code == 401


def test_lists_only_own_notifications(client):
    alice, bob = uuid.uuid4(), uuid.uuid4()
    _seed(alice, 2)
    _seed(bob, 1)
    r = client.get(BASE, headers=auth(Role.CUSTOMER, alice))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 4 and body["page"] == 1 and body["total_pages"] == 1
    item = body["items"][0]
    assert set(item) == {"id", "template", "subject", "body", "subject_tr", "body_tr", "channel", "status",
                         "payment_id", "read_at", "created_at"}
    assert item["template"] == "PAYMENT_COMPLETED" and "200.00 USD" in item["body"]
    r = client.get(BASE, headers=auth(Role.CUSTOMER, bob))
    assert r.json()["total"] == 2


def test_staff_also_see_only_their_own(client):
    _seed(uuid.uuid4(), 1)
    r = client.get(BASE, headers=auth(Role.ADMIN))
    assert r.status_code == 200 and r.json()["total"] == 0


def test_filters_and_pagination(client):
    alice = uuid.uuid4()
    _seed(alice, 3)
    h = auth(Role.CUSTOMER, alice)
    r = client.get(BASE, params={"channel": "IN_APP", "page_size": 2}, headers=h).json()
    assert r["total"] == 3 and len(r["items"]) == 2 and r["total_pages"] == 2
    assert {i["channel"] for i in r["items"]} == {"IN_APP"}
    r2 = client.get(BASE, params={"channel": "IN_APP", "page_size": 2, "page": 2}, headers=h).json()
    assert len(r2["items"]) == 1
    assert {i["id"] for i in r["items"]}.isdisjoint({i["id"] for i in r2["items"]})
    assert client.get(BASE, params={"channel": "SMS"}, headers=h).status_code == 400
    assert client.get(BASE, params={"page_size": 101}, headers=h).status_code == 400


def test_mark_read_idempotent_and_unread_count(client):
    alice = uuid.uuid4()
    _seed(alice, 2)
    h = auth(Role.CUSTOMER, alice)
    assert client.get(f"{BASE}/unread-count", headers=h).json() == {"count": 2}  # IN_APP only

    in_app = client.get(BASE, params={"channel": "IN_APP"}, headers=h).json()["items"][0]
    r = client.post(f"{BASE}/{in_app['id']}/read", headers=h)
    assert r.status_code == 200 and r.json()["read_at"] is not None
    first_read_at = r.json()["read_at"]
    r = client.post(f"{BASE}/{in_app['id']}/read", headers=h)
    assert r.status_code == 200 and r.json()["read_at"] == first_read_at
    assert client.get(f"{BASE}/unread-count", headers=h).json() == {"count": 1}

    unread = client.get(BASE, params={"unread": "true", "channel": "IN_APP"}, headers=h).json()
    assert unread["total"] == 1
    read = client.get(BASE, params={"unread": "false"}, headers=h).json()
    assert read["total"] == 1 and read["items"][0]["id"] == in_app["id"]


def test_cannot_read_someone_elses_notification(client):
    alice, mallory = uuid.uuid4(), uuid.uuid4()
    _seed(alice, 1)
    item = client.get(BASE, headers=auth(Role.CUSTOMER, alice)).json()["items"][0]
    r = client.post(f"{BASE}/{item['id']}/read", headers=auth(Role.CUSTOMER, mallory))
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert client.post(f"{BASE}/{uuid.uuid4()}/read", headers=auth(Role.CUSTOMER, alice)).status_code == 404
    # still unread for the owner / sahibi için hâlâ okunmadı
    assert client.get(f"{BASE}/unread-count", headers=auth(Role.CUSTOMER, alice)).json() == {"count": 1}


def test_internal_outbox_stats_requires_token(client):
    _seed(uuid.uuid4(), 1)
    assert client.get("/internal/v1/outbox/stats").status_code == 403
    assert client.get("/internal/v1/outbox/stats", headers={"X-Internal-Token": "wrong"}).status_code == 403
    r = client.get("/internal/v1/outbox/stats", headers={"X-Internal-Token": "test-internal-token"})
    assert r.status_code == 200
    assert r.json()["service"] == "notification-service" and r.json()["pending"] == 2


def test_health_endpoints(client):
    assert client.get("/health/live").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
