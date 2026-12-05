"""FastAPI integration: errors, correlation ids, auth dependencies, health, chaos. / FastAPI entegrasyonu."""

import uuid
from typing import Annotated

import redis
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from finflow_common.auth.principal import Principal
from finflow_common.auth.testing import generate_test_keypair, make_token
from finflow_common.auth.tokens import TokenVerifier
from finflow_common.chaos import Chaos, ChaosController
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import Role
from finflow_common.fastapi_support import (
    Page,
    PageParams,
    install_common,
    internal_token_dependency,
    page_params,
    principal_dependency,
    require_roles,
)
from finflow_common.money import PositiveAmount

_, PUBLIC = generate_test_keypair()
get_principal = principal_dependency(lambda: TokenVerifier(public_key=PUBLIC))
admin_only = require_roles(get_principal, Role.ADMIN)


class Body(BaseModel):
    amount: PositiveAmount


def make_app(chaos=None, ready_ok=True):
    app = FastAPI()

    def failing():
        raise ConnectionError("db down")

    install_common(app, "test-svc", readiness_checks={"db": (lambda: None) if ready_ok else failing}, chaos=chaos)

    @app.get("/me")
    def me(p: Annotated[Principal, Depends(get_principal)]):
        return {"id": str(p.user_id), "role": p.role}

    @app.get("/admin")
    def admin(p: Annotated[Principal, Depends(admin_only)]):
        return {"ok": True}

    @app.get("/internal/x", dependencies=[Depends(internal_token_dependency(lambda: "secret"))])
    def internal():
        return {"ok": True}

    @app.post("/money")
    def money(body: Body):
        return {"amount": body.amount}

    @app.get("/boom")
    def boom():
        raise ApiError(ErrorCode.INSUFFICIENT_FUNDS, "Not enough")

    @app.get("/crash")
    def crash():
        raise RuntimeError("unexpected")

    @app.get("/page")
    def page(p: Annotated[PageParams, Depends(page_params)]) -> Page[int]:
        return Page[int].build(list(range(p.offset, p.offset + p.page_size)), p.page, p.page_size, 45)

    return app


def test_errors_correlation_and_validation():
    c = TestClient(make_app(), raise_server_exceptions=False)
    r = c.get("/boom", headers={"X-Correlation-ID": "corr-abc-123"})
    assert r.status_code == 422
    assert r.json()["error"] == {"code": "INSUFFICIENT_FUNDS", "message": "Not enough", "details": {},
                                 "correlation_id": "corr-abc-123"}
    assert r.headers["X-Correlation-ID"] == "corr-abc-123"
    bad = c.post("/money", json={"amount": 10.5})  # float rejected
    assert bad.status_code == 400 and bad.json()["error"]["code"] == "VALIDATION_ERROR"
    assert c.post("/money", json={"amount": "10.50"}).json() == {"amount": "10.50"}  # string, never float
    assert c.get("/crash").json()["error"]["code"] == "INTERNAL_ERROR"
    assert c.get("/nope").json()["error"]["code"] == "NOT_FOUND"
    # malicious correlation ids are replaced
    assert c.get("/boom", headers={"X-Correlation-ID": "bad id\nINJECT"}).headers["X-Correlation-ID"] != "bad id\nINJECT"


def test_auth_dependencies():
    c = TestClient(make_app())
    assert c.get("/me").json()["error"]["code"] == "AUTHENTICATION_REQUIRED"
    uid = uuid.uuid4()
    r = c.get("/me", headers={"Authorization": f"Bearer {make_token(uid, Role.CUSTOMER)}"})
    assert r.json() == {"id": str(uid), "role": "CUSTOMER"}
    assert c.get("/admin", headers={"Authorization": f"Bearer {make_token(uid)}"}).status_code == 403
    assert c.get("/admin", headers={"Authorization": f"Bearer {make_token(uid, Role.ADMIN)}"}).status_code == 200
    assert c.get("/internal/x").status_code == 403
    assert c.get("/internal/x", headers={"X-Internal-Token": "secret"}).status_code == 200


def test_health_metrics_and_pagination():
    c = TestClient(make_app(ready_ok=False))
    assert c.get("/health/live").json()["status"] == "ok"
    ready = c.get("/health/ready")
    assert ready.status_code == 503 and ready.json()["checks"]["db"].startswith("error")
    c.get("/page")
    assert "finflow_http_requests_total" in c.get("/metrics").text
    body = c.get("/page?page=3&page_size=20").json()
    assert body["items"][0] == 40 and body["total_pages"] == 3


def test_chaos_unavailable_flag_with_real_redis():
    client = redis.Redis.from_url("redis://localhost:16379/14", decode_responses=True)
    try:
        client.ping()
    except redis.ConnectionError:
        import pytest

        pytest.skip("redis unavailable")
    ctl = ChaosController(client)
    ctl.clear("testsvc")
    chaos = Chaos("testsvc", client=client, ttl_cache=0)
    c = TestClient(make_app(chaos=chaos))
    assert c.get("/health/live").status_code == 200
    ctl.set("testsvc", "unavailable", "1", ttl_seconds=30)
    assert c.get("/page").status_code == 503
    assert c.get("/health/live").status_code == 200  # probes are never blocked
    assert {"service": "testsvc", "fault": "unavailable"}.items() <= ctl.list_active()[0].items()
    assert ctl.clear("testsvc") == 1
    assert c.get("/page").status_code == 200
    try:
        ctl.set("testsvc", "made_up_fault")
    except ValueError:
        pass
    else:  # pragma: no cover
        raise AssertionError("unknown faults must be rejected")
