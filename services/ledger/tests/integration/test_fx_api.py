"""FX positions / revaluation endpoints (rates dependency overridden). / FX uç noktaları."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from finflow_common import fx
from finflow_common.auth.testing import make_token
from finflow_common.events.schemas import Role

from ledger_service.api.fx import get_fx_rates
from ledger_service.main import app

RATES = fx.validate_rates(fx.DEFAULT_MID_RATES)


def auth(role: Role) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(uuid.uuid4(), role)}"}


@pytest.fixture
def client():
    app.dependency_overrides[get_fx_rates] = lambda: dict(RATES)
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.mark.parametrize(("role", "status"), [(Role.CUSTOMER, 403), (Role.FRAUD_ANALYST, 403), (Role.AUDITOR, 200),
                                          (Role.OPERATOR, 200), (Role.ADMIN, 200)])
def test_positions_authorization(client, role, status):
    resp = client.get("/api/v1/ledger/fx/positions", headers=auth(role))
    assert resp.status_code == status
    if status == 200:
        body = resp.json()
        assert set(body["positions"]) == {"USD", "EUR", "GBP", "TRY"} and body["base_currency"] == "USD"
        assert Decimal(body["unbooked_delta"]) == Decimal(body["net_position_base"]) - Decimal(
            body["booked_revaluation"])


@pytest.mark.parametrize(("role", "status"), [(Role.AUDITOR, 403), (Role.CUSTOMER, 403), (Role.OPERATOR, 201),
                                          (Role.ADMIN, 201)])
def test_run_revaluation_authorization_and_listing(client, role, status):
    resp = client.post("/api/v1/ledger/fx/revaluations", headers=auth(role))
    assert resp.status_code == status
    if status == 201:
        run = resp.json()
        assert run["reference"].startswith("FXREV-") and run["base_currency"] == "USD"
        listed = client.get("/api/v1/ledger/fx/revaluations", headers=auth(Role.AUDITOR)).json()["items"]
        assert run["reference"] in [r["reference"] for r in listed]


def test_rates_unavailable_is_503(monkeypatch):
    from ledger_service.api import fx as fx_api

    monkeypatch.setattr(fx_api.InternalClient, "get", lambda self, path, params=None: (_ for _ in ()).throw(
        ConnectionError("down")))
    with TestClient(app) as c:
        resp = c.get("/api/v1/ledger/fx/positions", headers=auth(Role.ADMIN))
    assert resp.status_code == 503 and resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
