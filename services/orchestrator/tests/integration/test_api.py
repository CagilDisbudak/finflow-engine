"""HTTP API and authorization (docs/api.md §4). / HTTP API ve yetkilendirme."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from finflow_common.auth.testing import generate_test_keypair, make_token
from finflow_common.events.schemas import PaymentType, Role

from orchestrator_service.config import OrchestratorSettings
from orchestrator_service.main import create_app
from tests.support.harness import DbSagaHarness
from tests.support.participants import World

INTERNAL = "test-internal-token"


@pytest.fixture
def client(db, database_url, monkeypatch):
    _, public = generate_test_keypair()
    monkeypatch.setenv("JWT_PUBLIC_KEY", public)
    settings = OrchestratorSettings(database_url=database_url, internal_api_token=INTERNAL)
    assert settings.jwt_public_key == public
    with TestClient(create_app(settings, db)) as c:
        yield c


def auth(role, user_id=None):
    return {"Authorization": f"Bearer {make_token(user_id or uuid.uuid4(), role)}"}


@pytest.fixture
def sagas(db):
    """One completed transfer (+ reversal), one stuck withdrawal, one parked transfer."""
    world = World()
    done = world.new_payment(PaymentType.TRANSFER)
    stuck = world.new_payment(PaymentType.WITHDRAWAL)
    h = DbSagaHarness(db, world)
    h.send(world.payments.requested(done.payment_id))
    h.run()
    h.send(world.payments.reversal(done.payment_id))
    h.run()
    # the withdrawal never gets replies → STUCK after the attempt budget
    h.send(world.payments.requested(stuck.payment_id))
    h.consume(h.inbound.popleft())
    for env in h.publish_outbox():
        world.route(env)
    for _ in range(h.settings.saga_max_attempts + 1):
        h.clock.now = h.next_due()
        h.recovery.run_once()
        for env in h.publish_outbox():
            world.route(env)
    assert h.saga(stuck.payment_id).status == "STUCK"
    return {"world": world, "harness": h, "done": done, "stuck": stuck}


def test_health_and_metrics(client):
    assert client.get("/health/live").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    assert client.get("/metrics").status_code == 200


def test_list_requires_authentication_and_staff_role(client, sagas):
    assert client.get("/api/v1/sagas").status_code == 401
    assert client.get("/api/v1/sagas", headers={"Authorization": "Bearer nope"}).status_code == 401
    for role in (Role.CUSTOMER, Role.FRAUD_ANALYST):
        r = client.get("/api/v1/sagas", headers=auth(role))
        assert r.status_code == 403 and r.json()["error"]["code"] == "PERMISSION_DENIED"
    for role in (Role.OPERATOR, Role.AUDITOR, Role.ADMIN):
        r = client.get("/api/v1/sagas", headers=auth(role))
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 3 and body["page"] == 1 and body["total_pages"] == 1
        assert {i["status"] for i in body["items"]} == {"COMPLETED", "STUCK"}


def test_list_filters_and_pagination(client, sagas):
    h = auth(Role.OPERATOR)
    assert client.get("/api/v1/sagas?status=STUCK", headers=h).json()["total"] == 1
    assert client.get("/api/v1/sagas?saga_type=REVERSAL", headers=h).json()["total"] == 1
    pid = sagas["done"].payment_id
    assert client.get(f"/api/v1/sagas?payment_id={pid}", headers=h).json()["total"] == 2
    page = client.get("/api/v1/sagas?page=2&page_size=2&ordering=created_at", headers=h).json()
    assert (page["page"], page["page_size"], len(page["items"]), page["total_pages"]) == (2, 2, 1, 2)
    bad = client.get("/api/v1/sagas?status=NOPE", headers=h)
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    assert client.get("/api/v1/sagas?ordering=id", headers=h).status_code == 400
    assert client.get("/api/v1/sagas?date_from=2000-01-01T00:00:00Z&date_to=2100-01-01T00:00:00Z",
                      headers=h).json()["total"] == 3


def test_stats_for_staff_only(client, sagas):
    assert client.get("/api/v1/sagas/stats", headers=auth(Role.CUSTOMER)).status_code == 403
    body = client.get("/api/v1/sagas/stats", headers=auth(Role.FRAUD_ANALYST)).json()
    assert body["by_status"]["COMPLETED"] == 2 and body["by_status"]["STUCK"] == 1
    assert body["active"] == 1 and body["stuck"] == 1
    assert body["by_type"] == {"TRANSFER": 1, "DEPOSIT": 0, "WITHDRAWAL": 1, "REVERSAL": 1}


def test_payment_owner_sees_sagas_without_internal_details(client, sagas):
    done = sagas["done"]
    r = client.get(f"/api/v1/sagas/{done.payment_id}", headers=auth(Role.CUSTOMER, done.initiator_id))
    assert r.status_code == 200
    items = r.json()["items"]
    assert [i["saga_type"] for i in items] == ["TRANSFER", "REVERSAL"]  # forward first
    assert items[0]["status"] == "COMPLETED" and items[0]["current_step"] == "COMPLETE"
    assert all(step["details"] == {} for i in items for step in i["steps"])
    assert {"step", "service", "status", "command_id", "reply_event_id", "started_at", "finished_at"} <= set(
        items[0]["steps"][0])


def test_other_customers_get_404_and_staff_see_details(client, sagas):
    done = sagas["done"]
    r = client.get(f"/api/v1/sagas/{done.payment_id}", headers=auth(Role.CUSTOMER))
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    staff = client.get(f"/api/v1/sagas/{done.payment_id}", headers=auth(Role.AUDITOR)).json()
    fraud_step = next(s for s in staff["items"][0]["steps"] if s["step"] == "FRAUD_CHECK")
    assert fraud_step["details"]["decision"] == "APPROVE"
    assert client.get(f"/api/v1/sagas/{uuid.uuid4()}", headers=auth(Role.ADMIN)).status_code == 404


def test_retry_is_admin_only_and_requires_stuck(client, sagas, db):
    stuck = sagas["harness"].saga(sagas["stuck"].payment_id)
    done = sagas["harness"].saga(sagas["done"].payment_id)
    url = f"/api/v1/sagas/{stuck.id}/retry"
    assert client.post(url, headers=auth(Role.OPERATOR)).status_code == 403
    assert client.post(url).status_code == 401
    r = client.post(url, headers=auth(Role.ADMIN))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "RUNNING" and body["attempts"] == 0 and body["failure_code"] is None
    assert body["steps"][-1]["status"] == "RETRIED" and body["steps"][-1]["details"]["manual"] is True
    again = client.post(url, headers=auth(Role.ADMIN))
    assert again.status_code == 409 and again.json()["error"]["code"] == "INVALID_STATE_TRANSITION"
    assert client.post(f"/api/v1/sagas/{done.id}/retry", headers=auth(Role.ADMIN)).status_code == 409
    assert client.post(f"/api/v1/sagas/{uuid.uuid4()}/retry", headers=auth(Role.ADMIN)).status_code == 404
    # the re-sent command and an audit record are in the outbox / komut ve denetim kaydı outbox'ta
    h = sagas["harness"]
    published = h.publish_outbox()
    assert any(e.event_type == "account.validate_payment" for e in published)
    audit = [e for e in published if e.event_type == "audit.recorded"]
    assert audit and audit[0].payload["action"] == "saga.retry" and audit[0].payload["actor_role"] == "ADMIN"
    # after the retry the saga can finish normally / yeniden denemeden sonra saga normal biter
    h.inbound.extend(r for e in published for r in h.world.route(e))
    h.run()
    assert h.saga(sagas["stuck"].payment_id).status == "COMPLETED"


def test_internal_endpoints_require_the_internal_token(client, sagas):
    for path in ("/internal/v1/sagas/stuck", "/internal/v1/sagas/stats", "/internal/v1/outbox/stats"):
        assert client.get(path).status_code == 403
        assert client.get(path, headers={"X-Internal-Token": "wrong"}).status_code == 403
    hdr = {"X-Internal-Token": INTERNAL}
    stuck = client.get("/internal/v1/sagas/stuck", headers=hdr).json()
    assert stuck["total"] == 1 and stuck["items"][0]["payment_id"] == str(sagas["stuck"].payment_id)
    assert client.get("/internal/v1/sagas/stats", headers=hdr).json()["stuck"] == 1
    outbox = client.get("/internal/v1/outbox/stats", headers=hdr).json()
    assert outbox["service"] == "orchestrator-service" and outbox["pending"] == 0


def test_openapi_is_served(client):
    paths = client.get("/openapi.json").json()["paths"]
    assert {"/api/v1/sagas", "/api/v1/sagas/stats", "/api/v1/sagas/{payment_id}",
            "/api/v1/sagas/{saga_id}/retry"} <= set(paths)
