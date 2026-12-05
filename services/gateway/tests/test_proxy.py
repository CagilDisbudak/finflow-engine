"""Reverse proxy: routing, header forwarding, streaming, error mapping. / Ters vekil testleri."""

from __future__ import annotations

import asyncio
import json
import uuid

import httpx
import pytest

from tests.conftest import Recorder, auth, running_gateway, token


async def test_routes_to_upstream_with_method_query_and_body(make_settings) -> None:
    rec = Recorder(
        lambda req, body: httpx.Response(
            202, json={"id": "p1", "echo": json.loads(body)}, headers={"Idempotent-Replayed": "true"}
        )
    )
    user = str(uuid.uuid4())
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.post(
            "/api/v1/payments/transfers?dry=1&x=a%20b",
            json={"amount": "200.00"},
            headers={
                **auth("CUSTOMER", user),
                "Idempotency-Key": "key-12345678",
                "X-Correlation-ID": "corr-abc-123",
                "Accept": "application/json",
                "Cookie": "session=secret",
                "X-Internal-Token": "leak",
                "X-Forwarded-For": "10.1.1.1",
                "Accept-Language": "tr",
            },
        )
    assert resp.status_code == 202
    assert resp.json()["echo"] == {"amount": "200.00"}
    assert resp.headers["idempotent-replayed"] == "true"
    assert resp.headers["x-correlation-id"] == "corr-abc-123"
    sent, body = rec.requests[0]
    assert sent.method == "POST"
    assert str(sent.url) == "http://payment.test/api/v1/payments/transfers?dry=1&x=a%20b"
    assert json.loads(body) == {"amount": "200.00"}
    assert sent.headers["authorization"].startswith("Bearer ")
    assert sent.headers["idempotency-key"] == "key-12345678"
    assert sent.headers["content-type"] == "application/json"
    assert sent.headers["content-length"] == str(len(body))
    assert sent.headers["accept"] == "application/json"
    assert sent.headers["accept-language"] == "tr"
    assert sent.headers["x-correlation-id"] == "corr-abc-123"
    assert sent.headers["x-forwarded-for"] == "10.1.1.1, 127.0.0.1"
    assert sent.headers["x-forwarded-proto"] == "http"
    assert sent.headers["accept-encoding"] == "gzip, deflate, br"  # client's own value is forwarded
    assert "cookie" not in sent.headers
    assert "x-internal-token" not in sent.headers


async def test_generates_correlation_id_when_missing(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        request = client.build_request("GET", "/api/v1/accounts", headers=auth())
        del request.headers["accept-encoding"]
        resp = await client.send(request)
    cid = resp.headers["x-correlation-id"]
    assert len(cid) == 36
    assert rec.last.headers["x-correlation-id"] == cid
    assert rec.last.headers["x-forwarded-for"] == "127.0.0.1"
    # Without a client preference the upstream must not compress. / İstemci tercihi yoksa sıkıştırma yok.
    assert rec.last.headers["accept-encoding"] == "identity"


@pytest.mark.parametrize(
    ("path", "host"),
    [
        ("/api/v1/auth/me", "identity.test"),
        ("/api/v1/admin/settings", "identity.test"),
        ("/api/v1/sagas/stats", "orchestrator.test"),
        ("/api/v1/ledger/accounts", "ledger.test"),
        ("/api/v1/fraud/alerts", "fraud.test"),
        ("/api/v1/notifications", "notification.test"),
        ("/api/v1/dashboard/metrics", "reporting.test"),
        ("/api/v1/events", "reporting.test"),
    ],
)
async def test_routing_table(make_settings, path: str, host: str) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get(path, headers=auth("ADMIN"))
    assert resp.status_code == 200
    assert rec.last.url.host == host
    assert rec.last.url.path == path


async def test_response_headers_propagated_and_hop_by_hop_dropped(make_settings) -> None:
    csv = b"id,amount\n1,200.00\n"
    rec = Recorder(
        lambda req, body: httpx.Response(
            200,
            content=csv,
            headers=[
                ("Content-Type", "text/csv"),
                ("Content-Disposition", 'attachment; filename="tx.csv"'),
                ("Connection", "close"),
                ("Server", "upstream"),
                ("X-Correlation-ID", "upstream-cid"),
                ("Access-Control-Allow-Origin", "*"),
                ("Set-Cookie", "a=1"),
                ("Set-Cookie", "b=2"),
                ("X-Custom", "yes"),
            ],
        )
    )
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/api/v1/reports/transactions?format=csv", headers=auth("OPERATOR"))
    assert resp.status_code == 200
    assert resp.content == csv
    assert resp.headers["content-disposition"] == 'attachment; filename="tx.csv"'
    assert resp.headers["content-type"] == "text/csv"
    assert resp.headers["x-custom"] == "yes"
    assert resp.headers.get_list("set-cookie") == ["a=1", "b=2"]
    assert resp.headers.get_list("x-correlation-id") != ["upstream-cid"]
    assert len(resp.headers.get_list("x-correlation-id")) == 1
    assert "access-control-allow-origin" not in resp.headers
    assert resp.headers.get("server") != "upstream"


async def test_large_body_streams_both_ways(make_settings) -> None:
    payload = b"x" * 300_000
    rec = Recorder(lambda req, body: httpx.Response(200, content=body[::-1]))
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.put(
            "/api/v1/admin/settings/blob",
            content=payload,
            headers={**auth("ADMIN"), "Content-Type": "application/octet-stream"},
        )
    assert resp.status_code == 200
    assert resp.content == payload[::-1]
    assert rec.requests[0][1] == payload


async def test_chunked_request_body_is_forwarded(make_settings) -> None:
    async def gen():
        yield b'{"a": '
        yield b'"b"}'

    rec = Recorder(lambda req, body: httpx.Response(200, content=body))
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.post("/api/v1/accounts", content=gen(), headers=auth())
    assert resp.content == b'{"a": "b"}'


async def test_body_too_large(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(proxy_max_body_bytes=10), rec.transport()) as (_, client):
        resp = await client.post("/api/v1/accounts", content=b"x" * 50, headers=auth())

        async def gen():
            yield b"x" * 8
            yield b"y" * 8

        chunked = await client.post("/api/v1/accounts", content=gen(), headers=auth())
    assert resp.status_code == 413
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"
    assert chunked.status_code == 413
    assert not rec.requests


async def test_jwks_is_proxied_publicly(make_settings) -> None:
    rec = Recorder(lambda req, body: httpx.Response(200, json={"keys": []}))
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/.well-known/jwks.json")
    assert resp.status_code == 200
    assert resp.json() == {"keys": []}
    assert rec.last.url == "http://identity.test/.well-known/jwks.json"


@pytest.mark.parametrize(
    "path",
    [
        "/internal/v1/outbox/stats",
        "/api/v1/payments/internal/v1/outbox/stats",
        "/api/v1/payments/%2e%2e/%2e%2e/internal/v1/outbox/stats",
        "/api/v1/payments/../../internal/v1/outbox/stats",
    ],
)
async def test_internal_never_routed(make_settings, path: str) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get(path, headers={**auth("ADMIN"), "X-Internal-Token": "test-internal-token"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert not rec.requests


async def test_unknown_routes_404(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        unknown = await client.get("/api/v1/unknown", headers=auth())
        gateway_owned = await client.get("/api/v1/system/nope", headers=auth("ADMIN"))
        outside = await client.get("/not-api")
    assert unknown.status_code == 404
    assert gateway_owned.status_code == 404
    assert outside.status_code == 404
    assert not rec.requests


@pytest.mark.parametrize(
    ("exc", "status", "code"),
    [
        (httpx.ConnectError("refused"), 503, "SERVICE_UNAVAILABLE"),
        (httpx.ConnectTimeout("slow connect"), 503, "SERVICE_UNAVAILABLE"),
        (httpx.ReadTimeout("slow"), 504, "SERVICE_UNAVAILABLE"),
        (httpx.RemoteProtocolError("Server disconnected"), 503, "SERVICE_UNAVAILABLE"),
        (httpx.PoolTimeout("pool"), 503, "SERVICE_UNAVAILABLE"),
    ],
)
async def test_upstream_transport_errors(make_settings, exc: Exception, status: int, code: str) -> None:
    rec = Recorder(lambda req, body: exc)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/api/v1/ledger/accounts", headers=auth("ADMIN"))
    assert resp.status_code == status
    body = resp.json()["error"]
    assert body["code"] == code
    assert body["details"]["upstream"] == "ledger"
    assert body["correlation_id"] == resp.headers["x-correlation-id"]


async def test_upstream_error_responses_pass_through(make_settings) -> None:
    error = {"error": {"code": "INSUFFICIENT_FUNDS", "message": "no", "details": {}, "correlation_id": "c"}}
    rec = Recorder(lambda req, body: httpx.Response(422, json=error))
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.post("/api/v1/payments/withdrawals", json={}, headers=auth())
    assert resp.status_code == 422
    assert resp.json() == error


async def test_head_and_options_are_proxied(make_settings) -> None:
    rec = Recorder(lambda req, body: httpx.Response(200, headers={"Content-Length": "0"}))
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        head = await client.head("/api/v1/accounts", headers=auth())
        options = await client.options("/api/v1/accounts", headers=auth())
    assert head.status_code == 200 and options.status_code == 200
    assert [r.method for r, _ in rec.requests] == ["HEAD", "OPTIONS"]


async def test_cors_preflight_and_exposed_headers(make_settings) -> None:
    rec = Recorder()
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        preflight = await client.options(
            "/api/v1/payments/transfers",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "authorization,idempotency-key,content-type",
            },
        )
        actual = await client.get("/api/v1/accounts", headers={**auth(), "Origin": "http://localhost:5173"})
        evil = await client.options(
            "/api/v1/accounts", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"}
        )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "idempotency-key" in preflight.headers["access-control-allow-headers"].lower()
    assert actual.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert "Idempotent-Replayed" in actual.headers["access-control-expose-headers"]
    assert evil.status_code == 400
    assert not [r for r, _ in rec.requests if r.method == "OPTIONS"]


async def test_client_cancellation_releases_half_open_trial(make_settings) -> None:
    """A cancelled half-open trial must not leave the breaker stuck. / Yarı açık deneme takılı kalmamalı."""
    gate = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        await gate.wait()
        return httpx.Response(200)

    settings = make_settings(circuit_failure_threshold=1, circuit_recovery_seconds=0.0)
    async with running_gateway(settings, httpx.MockTransport(slow)) as (app, client):
        breaker = app.state.runtime.registry.get("account").breaker
        breaker.record_failure()  # open → immediately half-open (recovery 0 s)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.1):
                await client.get("/api/v1/accounts", headers=auth())
        assert str(breaker.state) == "HALF_OPEN"  # re-opened then half-open again, trial slot free
        gate.set()
        resp = await client.get("/api/v1/accounts", headers=auth())
    assert resp.status_code == 200
    assert str(breaker.state) == "CLOSED"


async def test_token_type_refresh_rejected_even_on_proxy(make_settings) -> None:
    rec = Recorder()
    refresh = token(token_type="refresh")
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/api/v1/accounts", headers={"Authorization": f"Bearer {refresh}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "TOKEN_INVALID"
    assert not rec.requests
