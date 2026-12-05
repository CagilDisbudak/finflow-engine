"""HTTP API: authorization, review workflow, explanations, settings, stats (real PostgreSQL).

HTTP API: yetkilendirme, inceleme akışı, açıklamalar, ayarlar, istatistikler (gerçek PostgreSQL).
"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from finflow_common.events.schemas import FraudReviewed, Role
from fraud_service.api.deps import get_explanation_generator
from fraud_service.main import app
from fraud_service.services.llm import ExplanationGenerator, OpenAICompatibleProvider
from tests.conftest import auth
from tests.helpers import NOW, build_world, ctx, evaluate_command
from tests.integration.conftest import outbox

API = "/api/v1/fraud"


@pytest.fixture()
def client(db):
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _evaluate(handlers, amount: str, **world_kw) -> dict:
    world = build_world(handlers, **world_kw)
    cmd = evaluate_command(uuid.uuid4(), initiator=world.customer, source=world.source,
                           destination=world.destination, amount=amount, at=NOW)
    handlers["fraud.evaluate_payment"](cmd, ctx())
    return {"payment_id": cmd.payload["payment_id"], "saga_id": cmd.payload["saga_id"],
            "correlation_id": cmd.correlation_id, "customer": world.customer}


@pytest.fixture()
def open_alert(client, handlers) -> dict:
    info = _evaluate(handlers, "6000.00", source_age_days=2, destination_age_days=1)
    items = client.get(f"{API}/alerts", headers=auth(Role.FRAUD_ANALYST)).json()["items"]
    info["alert_id"] = next(i["id"] for i in items if i["payment_id"] == info["payment_id"])
    return info


# ---------------------------------------------------------------------------------- authorization
@pytest.mark.parametrize("method, path", [
    ("get", "/alerts"), ("get", f"/alerts/{uuid.uuid4()}"), ("post", f"/alerts/{uuid.uuid4()}/review"),
    ("post", f"/alerts/{uuid.uuid4()}/explain"), ("get", f"/assessments/{uuid.uuid4()}"), ("get", "/stats"),
    ("get", "/settings"), ("put", "/settings"),
])
def test_customers_are_forbidden_and_anonymous_is_unauthenticated(client, method, path):
    assert getattr(client, method)(API + path, headers=auth(Role.CUSTOMER)).status_code == 403
    response = getattr(client, method)(API + path)
    assert response.status_code == 401 and response.json()["error"]["code"] == "AUTHENTICATION_REQUIRED"


def test_invalid_token_is_rejected(client):
    response = client.get(f"{API}/alerts", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 401 and response.json()["error"]["code"] == "TOKEN_INVALID"


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.AUDITOR, Role.FRAUD_ANALYST, Role.ADMIN])
def test_staff_can_read_alerts_and_stats(client, open_alert, role):
    alerts = client.get(f"{API}/alerts", headers=auth(role))
    assert alerts.status_code == 200 and alerts.json()["total"] == 1
    assert client.get(f"{API}/alerts/{open_alert['alert_id']}", headers=auth(role)).status_code == 200
    assert client.get(f"{API}/assessments/{open_alert['payment_id']}", headers=auth(role)).status_code == 200
    assert client.get(f"{API}/stats", headers=auth(role)).status_code == 200


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.AUDITOR])
def test_read_only_roles_cannot_review_or_explain(client, open_alert, role):
    alert_id = open_alert["alert_id"]
    body = {"decision": "APPROVE"}
    assert client.post(f"{API}/alerts/{alert_id}/review", json=body, headers=auth(role)).status_code == 403
    assert client.post(f"{API}/alerts/{alert_id}/explain", headers=auth(role)).status_code == 403


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.AUDITOR, Role.FRAUD_ANALYST])
def test_only_admin_manages_settings(client, role):
    assert client.get(f"{API}/settings", headers=auth(role)).status_code == 403
    assert client.put(f"{API}/settings", json={"llm_enabled": True}, headers=auth(role)).status_code == 403


# ------------------------------------------------------------------------------------- alert views
def test_alert_shape_is_educational_and_amounts_are_strings(client, open_alert):
    body = client.get(f"{API}/alerts/{open_alert['alert_id']}", headers=auth(Role.FRAUD_ANALYST)).json()
    assert body["amount"] == "6000.00" and body["currency"] == "USD"
    assert (body["risk_level"], body["risk_score"], body["decision"], body["status"]) == ("HIGH", 65, "REVIEW", "OPEN")
    assert body["model"]["educational"] is True and "Educational" in body["model"]["disclaimer"]
    assert body["rule_hits"][0]["description_tr"]
    assert body["explanation"]["summary"] and body["explanation"]["summary_tr"]
    assert body["llm_explanation"] is None and body["reviewer_id"] is None


def test_assessment_endpoint(client, handlers):
    info = _evaluate(handlers, "25.00")
    body = client.get(f"{API}/assessments/{info['payment_id']}", headers=auth(Role.OPERATOR)).json()
    assert body["amount"] == "25.00" and body["risk_level"] in {"LOW", "MEDIUM"}
    assert body["model"]["educational"] is True and len(body["features"]) == 9
    assert client.get(f"{API}/assessments/{uuid.uuid4()}", headers=auth(Role.OPERATOR)).status_code == 404
    assert client.get(f"{API}/alerts/{uuid.uuid4()}", headers=auth(Role.OPERATOR)).status_code == 404


def test_alert_list_filters_search_and_pagination(client, handlers):
    high = _evaluate(handlers, "6000.00", source_age_days=2, destination_age_days=1)
    medium = _evaluate(handlers, "5000.00")
    h = auth(Role.FRAUD_ANALYST)
    assert client.get(f"{API}/alerts", params={"status": "OPEN"}, headers=h).json()["total"] == 1
    assert client.get(f"{API}/alerts", params={"risk_level": "MEDIUM"}, headers=h).json()["total"] == 1
    found = client.get(f"{API}/alerts", params={"search": high["payment_id"]}, headers=h).json()
    assert [i["payment_id"] for i in found["items"]] == [high["payment_id"]]
    by_rule = client.get(f"{API}/alerts", params={"search": "NEW_ACCOUNT"}, headers=h).json()
    assert by_rule["total"] == 1
    by_customer = client.get(f"{API}/alerts", params={"search": str(medium["customer"])}, headers=h).json()
    assert by_customer["items"][0]["payment_id"] == medium["payment_id"]
    page = client.get(f"{API}/alerts", params={"page": 2, "page_size": 1}, headers=h).json()
    assert (page["page"], page["page_size"], page["total"], page["total_pages"], len(page["items"])) == (2, 1, 2, 2, 1)
    dated = client.get(f"{API}/alerts", params={"date_from": "2999-01-01T00:00:00Z"}, headers=h).json()
    assert dated["total"] == 0
    assert client.get(f"{API}/alerts", params={"date_to": "2999-01-01T00:00:00Z"}, headers=h).json()["total"] == 2
    assert client.get(f"{API}/alerts", params={"status": "BOGUS"}, headers=h).status_code == 400


# ---------------------------------------------------------------------------------- review workflow
def test_review_approves_open_alert_and_emits_events(client, open_alert):
    analyst = uuid.uuid4()
    response = client.post(f"{API}/alerts/{open_alert['alert_id']}/review",
                           json={"decision": "APPROVE", "notes": "Customer confirmed by phone"},
                           headers=auth(Role.FRAUD_ANALYST, analyst))
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "APPROVED" and body["reviewer_id"] == str(analyst) and body["reviewed_at"]
    [event] = outbox("fraud.reviewed")
    reviewed = FraudReviewed.model_validate(event.payload)
    assert reviewed.saga_id == uuid.UUID(open_alert["saga_id"]) and reviewed.decision == "APPROVE"
    assert reviewed.reviewer_id == analyst and reviewed.notes == "Customer confirmed by phone"
    assert event.key == open_alert["payment_id"] and event.correlation_id == open_alert["correlation_id"]
    [audit] = outbox("audit.recorded")
    assert audit.payload["action"] == "fraud.alert.review" and audit.payload["actor_id"] == str(analyst)
    assert audit.payload["resource_id"] == open_alert["alert_id"]


def test_review_reject_and_second_review_conflicts(client, open_alert):
    url = f"{API}/alerts/{open_alert['alert_id']}/review"
    assert client.post(url, json={"decision": "REJECT"}, headers=auth(Role.ADMIN)).json()["status"] == "REJECTED"
    again = client.post(url, json={"decision": "APPROVE"}, headers=auth(Role.FRAUD_ANALYST))
    assert again.status_code == 409 and again.json()["error"]["code"] == "CONFLICT"
    assert again.json()["error"]["details"]["status"] == "REJECTED"
    assert len(outbox("fraud.reviewed")) == 1


def test_only_open_alerts_can_be_reviewed(client, handlers):
    medium = _evaluate(handlers, "5000.00")
    alert = client.get(f"{API}/alerts", params={"search": medium["payment_id"]}, headers=auth(Role.ADMIN)).json()
    alert_id = alert["items"][0]["id"]
    assert alert["items"][0]["status"] == "AUTO_APPROVED"
    response = client.post(f"{API}/alerts/{alert_id}/review", json={"decision": "REJECT"},
                           headers=auth(Role.FRAUD_ANALYST))
    assert response.status_code == 409 and outbox("fraud.reviewed") == []
    missing = client.post(f"{API}/alerts/{uuid.uuid4()}/review", json={"decision": "REJECT"},
                          headers=auth(Role.FRAUD_ANALYST))
    assert missing.status_code == 404


def test_review_body_validation(client, open_alert):
    url = f"{API}/alerts/{open_alert['alert_id']}/review"
    for body in ({"decision": "MAYBE"}, {}, {"decision": "APPROVE", "notes": "x" * 2001},
                 {"decision": "APPROVE", "extra": 1}):
        assert client.post(url, json=body, headers=auth(Role.FRAUD_ANALYST)).status_code == 400


# ------------------------------------------------------------------------------------- explanations
def test_explain_uses_template_when_llm_disabled(client, open_alert):
    url = f"{API}/alerts/{open_alert['alert_id']}/explain"
    body = client.post(url, headers=auth(Role.FRAUD_ANALYST)).json()
    llm = body["llm_explanation"]
    assert llm["source"] == "template" and llm["fallback_reason"] == "llm_disabled"
    assert "65/100" in llm["text_en"] and "YÜKSEK" in llm["text_tr"]
    again = client.post(url, headers=auth(Role.FRAUD_ANALYST)).json()["llm_explanation"]
    assert again["generated_at"] == llm["generated_at"]  # stored result is returned / saklanan sonuç
    assessment = client.get(f"{API}/assessments/{open_alert['payment_id']}", headers=auth(Role.ADMIN)).json()
    assert assessment["llm_explanation"]["source"] == "template"
    assert body["decision"] == "REVIEW" and body["status"] == "OPEN"  # explanation changes nothing


def test_explain_with_fake_llm_client(client, open_alert):
    calls: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "The amount is unusually large.\n---\nTutar olağandışı yüksek."}}]})

    provider = OpenAICompatibleProvider(base_url="http://llm.test/v1", model="local-model",
                                        transport=httpx.MockTransport(handler))
    app.dependency_overrides[get_explanation_generator] = lambda: ExplanationGenerator(provider)
    assert client.put(f"{API}/settings", json={"llm_enabled": True}, headers=auth(Role.ADMIN)).status_code == 200
    url = f"{API}/alerts/{open_alert['alert_id']}/explain?refresh=true"
    llm = client.post(url, headers=auth(Role.FRAUD_ANALYST)).json()["llm_explanation"]
    assert llm["source"] == "llm" and llm["model"] == "local-model"
    assert llm["text_tr"] == "Tutar olağandışı yüksek."
    sent = calls[0]["messages"][1]["content"]
    assert open_alert["payment_id"] not in sent and str(open_alert["customer"]) not in sent
    assert "FF12" not in sent and '"risk_score": 65' in sent
    assert client.post(f"{API}/alerts/{uuid.uuid4()}/explain", headers=auth(Role.ADMIN)).status_code == 404


def test_explain_falls_back_when_llm_fails(client, open_alert):
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout", request=request)

    provider = OpenAICompatibleProvider(base_url="http://llm.test/v1", model="local-model",
                                        transport=httpx.MockTransport(timeout))
    app.dependency_overrides[get_explanation_generator] = lambda: ExplanationGenerator(provider)
    client.put(f"{API}/settings", json={"llm_enabled": True}, headers=auth(Role.ADMIN))
    llm = client.post(f"{API}/alerts/{open_alert['alert_id']}/explain",
                      headers=auth(Role.FRAUD_ANALYST)).json()["llm_explanation"]
    assert llm["source"] == "template" and llm["fallback_reason"] == "llm_error: LLMError"


# ------------------------------------------------------------------------------------ stats/settings
def test_stats(client, handlers, open_alert):
    _evaluate(handlers, "5000.00")
    _evaluate(handlers, "10.00")
    body = client.get(f"{API}/stats", headers=auth(Role.AUDITOR)).json()
    assert body["risk_distribution"]["HIGH"] == 1 and body["risk_distribution"]["MEDIUM"] == 1
    assert sum(body["risk_distribution"].values()) == body["total_assessments"] == 3
    assert body["decisions"]["REVIEW"] == 1 and body["open_alerts"] == 1
    assert body["alerts_by_status"]["AUTO_APPROVED"] == 1
    assert body["model"]["educational"] is True and body["model"]["version"] == "iforest-v1"
    assert body["model"]["evaluation"]["roc_auc"] > 0.9 and body["model"]["trained_at"]


def test_settings_read_and_update(client):
    admin = uuid.uuid4()
    current = client.get(f"{API}/settings", headers=auth(Role.ADMIN)).json()
    assert (current["medium_threshold"], current["high_threshold"], current["critical_threshold"]) == (30, 60, 85)
    assert current["large_amount"] == "5000.00" and current["llm_enabled"] is False
    assert current["llm_provider"] == "none" and current["velocity_window_minutes"] == 10
    updated = client.put(f"{API}/settings", json={"large_amount": "7500.50", "velocity_max_count": 8,
                                                  "high_threshold": 55}, headers=auth(Role.ADMIN, admin)).json()
    assert updated["large_amount"] == "7500.50" and updated["velocity_max_count"] == 8
    assert updated["high_threshold"] == 55 and updated["updated_by"] == str(admin)
    [audit] = outbox("audit.recorded")
    assert audit.payload["action"] == "fraud.settings.update"
    assert audit.payload["details"]["after"]["large_amount"] == "7500.50"


@pytest.mark.parametrize("body", [
    {"medium_threshold": 70},                     # medium >= high
    {"critical_threshold": 50},                   # critical <= high
    {"large_amount": 5000.5},                     # float amounts are rejected
    {"large_amount": "-1.00"},
    {"velocity_window_minutes": 0},
    {"unknown_field": 1},
])
def test_settings_validation(client, body):
    response = client.put(f"{API}/settings", json=body, headers=auth(Role.ADMIN))
    assert response.status_code == 400 and response.json()["error"]["code"] == "VALIDATION_ERROR"


def test_settings_change_affects_new_assessments(client, handlers):
    client.put(f"{API}/settings", json={"large_amount": "100.00"}, headers=auth(Role.ADMIN))
    info = _evaluate(handlers, "150.00")
    body = client.get(f"{API}/assessments/{info['payment_id']}", headers=auth(Role.ADMIN)).json()
    assert "LARGE_AMOUNT" in {h["rule"] for h in body["rule_hits"]}


# ------------------------------------------------------------------------------------- internal/ops
def test_internal_outbox_stats_requires_token(client, handlers):
    _evaluate(handlers, "10.00")
    assert client.get("/internal/v1/outbox/stats").status_code == 403
    body = client.get("/internal/v1/outbox/stats", headers={"X-Internal-Token": "test-internal-token"}).json()
    assert body["service"] == "fraud-service" and body["pending"] == 1


def test_health_and_metrics(client):
    assert client.get("/health/live").json()["status"] == "ok"
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"]["database"] == "ok"
    assert client.get("/metrics").status_code == 200
    assert "educational" in client.get("/openapi.json").json()["info"]["title"]
