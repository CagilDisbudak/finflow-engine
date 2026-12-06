"""JWT pre-verification (static key and JWKS). / JWT ön doğrulaması (sabit anahtar ve JWKS)."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from cryptography.hazmat.primitives import serialization
from jwt.algorithms import RSAAlgorithm

from tests.conftest import PUBLIC_KEY, Recorder, auth, running_gateway, token


@pytest.mark.parametrize(
    ("headers", "code"),
    [
        ({}, "AUTHENTICATION_REQUIRED"),
        ({"Authorization": "Basic abc"}, "TOKEN_INVALID"),
        ({"Authorization": "Bearer not-a-jwt"}, "TOKEN_INVALID"),
        ({"Authorization": f"Bearer {token(ttl=-120)}"}, "TOKEN_EXPIRED"),
        ({"Authorization": f"Bearer {token(audience='other')}"}, "TOKEN_INVALID"),
        ({"Authorization": f"Bearer {token(issuer='evil')}"}, "TOKEN_INVALID"),
    ],
)
async def test_protected_routes_require_valid_token(make_settings, headers: dict[str, str], code: str) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        proxied = await client.get("/api/v1/payments", headers=headers)
        owned = await client.get("/api/v1/system/health", headers=headers)
    for resp in (proxied, owned):
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == code
        assert resp.headers["x-correlation-id"]
    assert not rec.requests


async def test_public_routes_need_no_token(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        for path in ("/api/v1/auth/login", "/api/v1/auth/register", "/api/v1/auth/refresh"):
            resp = await client.post(path, json={})
            assert resp.status_code == 200, path
        info = await client.get("/api/v1/system/info")
        docs = await client.get("/api/v1/docs")
        live = await client.get("/health/live")
        metrics = await client.get("/metrics")
    assert info.status_code == 200 and info.json()["educational_simulation"] is True
    assert docs.status_code == 200 and "swagger" in docs.text.lower()
    assert live.status_code == 200
    assert metrics.status_code == 200 and "finflow_gateway_upstream_requests_total" in metrics.text
    assert [r.url.path for r, _ in rec.requests] == [
        "/api/v1/auth/login",
        "/api/v1/auth/register",
        "/api/v1/auth/refresh",
    ]


async def test_logout_and_me_require_token(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        me = await client.get("/api/v1/auth/me")
        ok = await client.get("/api/v1/auth/me", headers=auth())
    assert me.status_code == 401
    assert ok.status_code == 200


# ------------------------------------------------------------------------------------------- JWKS mode
@pytest.fixture
def jwks_server() -> Iterator[str]:
    public = serialization.load_pem_public_key(PUBLIC_KEY.encode())
    jwk = json.loads(RSAAlgorithm.to_jwk(public))
    jwk.update({"kid": "test", "use": "sig", "alg": "RS256"})
    payload = json.dumps({"keys": [jwk]}).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/.well-known/jwks.json"
    server.shutdown()


async def test_jwks_verification(make_settings, jwks_server: str) -> None:
    rec = Recorder()
    settings = make_settings(jwt_public_key=None, jwks_url=jwks_server)
    async with running_gateway(settings, rec.transport()) as (app, client):
        authenticator = app.state.runtime.authenticator
        assert authenticator.offload is True
        ok = await client.get("/api/v1/accounts", headers=auth())
        assert authenticator.known_kids == {"test"}
        again = await client.get("/api/v1/accounts", headers=auth("ADMIN"))  # inline path (cached key)
        expired = await client.get("/api/v1/accounts", headers=auth(ttl=-120))
        bad = await client.get("/api/v1/accounts", headers={"Authorization": "Bearer x.y.z"})
    assert ok.status_code == 200 and again.status_code == 200
    assert expired.json()["error"]["code"] == "TOKEN_EXPIRED"
    assert bad.status_code == 401


async def test_jwks_unreachable_returns_503(make_settings) -> None:
    rec = Recorder()
    settings = make_settings(jwt_public_key=None, jwks_url="http://127.0.0.1:9/.well-known/jwks.json")
    async with running_gateway(settings, rec.transport()) as (_, client):
        resp = await client.get("/api/v1/accounts", headers=auth())
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert not rec.requests


def test_fresh_auth_mints_the_token_at_request_time(monkeypatch):
    """Simulates a laptop sleeping for an hour mid-suite: the header still carries a token issued "now".

    Bir saatlik uyku sonrası bile başlık o anda üretilmiş bir token taşır."""
    import time

    import jwt

    from tests.conftest import FreshAuth

    headers = FreshAuth("ADMIN")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 3600)
    claims = jwt.decode(headers["Authorization"].removeprefix("Bearer "), options={"verify_signature": False})
    assert claims["iat"] >= real() + 3600 - 5 and claims["role"] == "ADMIN"
    assert dict(headers).keys() == {"Authorization"}
