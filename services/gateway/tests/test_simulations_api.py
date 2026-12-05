"""Failure simulation API: authorization, chaos switch, fault management. / Simülasyon API yetkilendirme ve hatalar."""

from __future__ import annotations

import pytest
from finflow_common.chaos import KNOWN_FAULTS

from tests.conftest import auth, requires_redis, running_gateway

pytestmark = [requires_redis]
BASE = "/api/v1/admin/simulations"
SCENARIO_IDS = {
    "duplicate-request-timeout",
    "payment-service-crash",
    "ledger-outage",
    "kafka-interruption",
    "duplicate-events",
    "delayed-delivery",
    "fraud-rejection",
    "concurrent-withdrawals",
    "saga-failure",
    "notification-failure",
    "network-timeout",
}


@pytest.fixture
def cleanup_chaos(sync_redis):
    created: list[str] = []
    yield created
    if created:
        sync_redis.delete(*created)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", BASE),
        ("POST", f"{BASE}/faults"),
        ("DELETE", f"{BASE}/faults"),
        ("GET", f"{BASE}/runs"),
        ("GET", f"{BASE}/runs/abc"),
        ("POST", f"{BASE}/ledger-outage/run"),
    ],
)
async def test_requires_admin(make_settings, method: str, path: str) -> None:
    async with running_gateway(make_settings()) as (_, client):
        anonymous = await client.request(method, path)
        customer = await client.request(method, path, headers=auth("CUSTOMER"))
        operator = await client.request(method, path, headers=auth("OPERATOR"))
    assert anonymous.status_code == 401
    assert customer.status_code == 403 and operator.status_code == 403
    assert customer.json()["error"]["code"] == "PERMISSION_DENIED"


async def test_chaos_disabled_returns_403_with_explanation(make_settings) -> None:
    async with running_gateway(make_settings(chaos_enabled=False)) as (_, client):
        listing = await client.get(BASE, headers=auth("ADMIN"))
        run = await client.post(f"{BASE}/ledger-outage/run", headers=auth("ADMIN"))
        fault = await client.post(
            f"{BASE}/faults", json={"service": "ledger", "fault": "unavailable"}, headers=auth("ADMIN")
        )
    for resp in (listing, run, fault):
        assert resp.status_code == 403
        assert "CHAOS_ENABLED=true" in resp.json()["error"]["message"]


async def test_list_set_and_clear_faults(make_settings, sync_redis, cleanup_chaos) -> None:
    admin = auth("ADMIN")
    cleanup_chaos += ["chaos:ledger:unavailable", "chaos:payment:delay_ms", "chaos:fraud:force_fraud_decision"]
    async with running_gateway(make_settings()) as (_, client):
        created = await client.post(
            f"{BASE}/faults",
            headers=admin,
            json={"service": "ledger", "fault": "unavailable", "value": "1", "ttl_seconds": 120},
        )
        delay = await client.post(
            f"{BASE}/faults", headers=admin, json={"service": "payment", "fault": "delay_ms", "value": 3000}
        )
        fraud = await client.post(
            f"{BASE}/faults",
            headers=admin,
            json={"service": "fraud", "fault": "force_fraud_decision", "value": "reject"},
        )
        listing = (await client.get(BASE, headers=admin)).json()
        cleared_one = await client.delete(
            f"{BASE}/faults", params={"service": "ledger", "fault": "unavailable"}, headers=admin
        )
        cleared_service = await client.delete(f"{BASE}/faults", params={"service": "payment"}, headers=admin)
        cleared_fraud = await client.delete(f"{BASE}/faults", params={"fault": "force_fraud_decision"}, headers=admin)
    assert created.status_code == 201
    assert created.json() == {"service": "ledger", "fault": "unavailable", "value": "1", "ttl_seconds": 120}
    assert delay.json()["value"] == "3000" and delay.json()["ttl_seconds"] == 300
    assert fraud.json()["value"] == "REJECT"
    assert {s["id"] for s in listing["scenarios"]} == SCENARIO_IDS
    assert all(s["name_tr"] and s["description_tr"] for s in listing["scenarios"])
    assert listing["known_faults"] == KNOWN_FAULTS
    active = {(f["service"], f["fault"]): f for f in listing["active_faults"]}
    assert active[("ledger", "unavailable")]["value"] == "1"
    assert 0 < active[("ledger", "unavailable")]["ttl_seconds"] <= 120
    assert ("payment", "delay_ms") in active
    assert "payment" in listing["services"] and "gateway" not in listing["services"]
    assert cleared_one.json()["cleared"] == 1
    assert cleared_service.json()["cleared"] == 1
    assert cleared_fraud.json()["cleared"] == 1
    assert not sync_redis.exists(
        "chaos:ledger:unavailable", "chaos:payment:delay_ms", "chaos:fraud:force_fraud_decision"
    )


@pytest.mark.parametrize(
    "body",
    [
        {"service": "gateway", "fault": "unavailable"},
        {"service": "ledger", "fault": "explode"},
        {"service": "payment", "fault": "delay_ms", "value": "soon"},
        {"service": "payment", "fault": "delay_ms", "value": "999999"},
        {"service": "fraud", "fault": "force_fraud_decision", "value": "MAYBE"},
        {"service": "ledger", "fault": "unavailable", "ttl_seconds": 0},
        {"fault": "unavailable"},
    ],
)
async def test_fault_validation(make_settings, body: dict) -> None:
    async with running_gateway(make_settings()) as (_, client):
        resp = await client.post(f"{BASE}/faults", json=body, headers=auth("ADMIN"))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


async def test_clear_validation_and_empty_value_default(make_settings, sync_redis, cleanup_chaos) -> None:
    cleanup_chaos.append("chaos:notification:fail_processing")
    async with running_gateway(make_settings()) as (_, client):
        bad = await client.delete(f"{BASE}/faults", params={"service": "nope"}, headers=auth("ADMIN"))
        empty = await client.post(
            f"{BASE}/faults",
            headers=auth("ADMIN"),
            json={"service": "notification", "fault": "fail_processing", "value": ""},
        )
    assert bad.status_code == 400
    assert empty.json()["value"] == "1"
    assert sync_redis.get("chaos:notification:fail_processing") == "1"


async def test_unknown_scenario_and_run(make_settings) -> None:
    async with running_gateway(make_settings()) as (_, client):
        unknown = await client.post(f"{BASE}/does-not-exist/run", headers=auth("ADMIN"))
        missing = await client.get(f"{BASE}/runs/00000000-0000-0000-0000-000000000000", headers=auth("ADMIN"))
        runs = await client.get(f"{BASE}/runs", headers=auth("ADMIN"))
    assert unknown.status_code == 404
    assert missing.status_code == 404
    assert runs.json() == {"items": []}


async def test_fault_store_unavailable(make_settings) -> None:
    settings = make_settings(chaos_redis_url="redis://127.0.0.1:1/0", redis_url="redis://127.0.0.1:1/0")
    async with running_gateway(settings) as (_, client):
        fault = await client.post(
            f"{BASE}/faults", json={"service": "ledger", "fault": "unavailable"}, headers=auth("ADMIN")
        )
        run = await client.post(f"{BASE}/ledger-outage/run", headers=auth("ADMIN"))
    assert fault.status_code == 503 and fault.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert run.status_code == 503
