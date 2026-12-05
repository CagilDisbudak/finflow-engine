"""Aggregated OpenAPI document and Swagger UI. / Birleştirilmiş OpenAPI belgesi."""

from __future__ import annotations

import httpx

from gateway_service.openapi_merge import merge_specs, prefix_refs
from tests.conftest import Recorder, running_gateway

PAYMENT_SPEC = {
    "openapi": "3.1.0",
    "info": {"title": "Payment Service", "version": "1"},
    "paths": {
        "/api/v1/payments/transfers": {
            "post": {
                "operationId": "create_transfer",
                "requestBody": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Transfer"}}}},
                "responses": {
                    "202": {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Payment"}}}}
                },
            }
        },
        "/api/v1/payments/{id}": {
            "parameters": [{"$ref": "#/components/parameters/Id"}],
            "get": {"operationId": "get_payment", "tags": ["payments"]},
        },
        "/internal/v1/outbox/stats": {"get": {"operationId": "outbox"}},
        "/health/ready": {"get": {"operationId": "ready"}},
        "/api/v1/accounts": {"get": {"operationId": "not_mine"}},
    },
    "components": {
        "schemas": {
            "Transfer": {"type": "object"},
            "Payment": {
                "oneOf": [{"$ref": "#/components/schemas/Transfer"}],
                "discriminator": {"propertyName": "t", "mapping": {"t": "#/components/schemas/Transfer"}},
            },
            "ErrorBody": {"type": "object", "properties": {"code": {"type": "string"}}},
        },
        "parameters": {"Id": {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}},
        "securitySchemes": {"HTTPBearer": {"type": "http", "scheme": "bearer"}},
    },
}
IDENTITY_SPEC = {
    "openapi": "3.0.3",
    "info": {"title": "Identity"},
    "paths": {
        "/api/v1/auth/login": {"post": {"operationId": "login", "security": [{"jwtAuth": []}]}},
        "/api/v1/auth/me": {"get": {"operationId": "me"}},
    },
    "components": {"schemas": {"ErrorBody": {"type": "object", "properties": {"detail": {"type": "string"}}}}},
}


def upstreams(request: httpx.Request, body: bytes) -> httpx.Response | Exception:
    host = request.url.host.split(".")[0]
    if request.url.path != "/openapi.json":
        return httpx.Response(404)
    if host == "payment":
        return httpx.Response(200, json=PAYMENT_SPEC)
    if host == "identity":
        return httpx.Response(200, json=IDENTITY_SPEC)
    if host == "ledger":
        return httpx.ConnectError("down")
    if host == "fraud":
        return httpx.Response(200, text="openapi: 3.0.3")
    if host == "reporting":
        return httpx.Response(200, json={"not": "a spec"})
    return httpx.Response(500)


async def test_merged_openapi(make_settings) -> None:
    rec = Recorder(upstreams)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        resp = await client.get("/openapi.json")
        cached = await client.get("/openapi.json")
        calls_after_cache = len(rec.requests)
        await client.get("/openapi.json?refresh=true")
    assert resp.status_code == 200
    doc = resp.json()
    assert cached.json() == doc
    assert len(rec.requests) == calls_after_cache + 8  # refresh refetches all upstreams
    paths = doc["paths"]
    assert "/api/v1/payments/transfers" in paths and "/api/v1/payments/{id}" in paths
    assert "/internal/v1/outbox/stats" not in paths and "/health/ready" not in paths
    assert "/api/v1/accounts" not in paths  # payment cannot publish another service's prefix
    assert "/api/v1/system/health" in paths and "/api/v1/admin/simulations/faults" in paths
    schemas = doc["components"]["schemas"]
    assert {"payment_Transfer", "payment_Payment", "payment_ErrorBody", "identity_ErrorBody"} <= set(schemas)
    transfer = paths["/api/v1/payments/transfers"]["post"]
    assert transfer["operationId"] == "payment_create_transfer"
    assert transfer["tags"] == ["payment"]
    assert transfer["security"] == [{"bearerAuth": []}]
    assert (
        transfer["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        == "#/components/schemas/payment_Transfer"
    )
    assert schemas["payment_Payment"]["discriminator"]["mapping"]["t"] == "#/components/schemas/payment_Transfer"
    assert paths["/api/v1/payments/{id}"]["parameters"][0]["$ref"] == "#/components/parameters/payment_Id"
    assert paths["/api/v1/payments/{id}"]["get"]["tags"] == ["payments"]
    assert paths["/api/v1/auth/login"]["post"]["security"] == []  # public route
    assert paths["/api/v1/auth/me"]["get"]["security"] == [{"bearerAuth": []}]
    assert set(doc["components"]["securitySchemes"]) == {"bearerAuth"}
    status = {s["name"]: s["status"] for s in doc["x-finflow-services"]}
    assert status["payment"] == "ok" and status["gateway"] == "ok"
    assert status["ledger"] == "unavailable" and status["fraud"] == "unavailable"
    assert status["reporting"] == "unavailable" and status["account"] == "unavailable"


async def test_service_docs(make_settings) -> None:
    rec = Recorder(upstreams)
    async with running_gateway(make_settings(), rec.transport()) as (_, client):
        ui = await client.get("/api/v1/docs/payment")
        spec = await client.get("/api/v1/docs/payment/openapi.json")
        down = await client.get("/api/v1/docs/ledger/openapi.json")
        unknown = await client.get("/api/v1/docs/nope")
        unknown_spec = await client.get("/api/v1/docs/nope/openapi.json")
    assert ui.status_code == 200 and "/api/v1/docs/payment/openapi.json" in ui.text
    assert set(spec.json()["paths"]) == {"/api/v1/payments/transfers", "/api/v1/payments/{id}"}
    assert down.status_code == 503
    assert unknown.status_code == 404 and unknown_spec.status_code == 404


def test_merge_conflicts_and_helpers() -> None:
    spec = {"paths": {"/api/v1/system/info": {"get": {}}}, "components": {"schemas": "invalid"}}
    doc = merge_specs([("gateway", spec, None), ("gateway", spec, None)], version="1")
    assert doc["x-finflow-services"][1]["conflicts"] == ["/api/v1/system/info"]
    assert prefix_refs({"$ref": "#/components/weird"}, "x") == {"$ref": "#/components/weird"}
    assert prefix_refs([{"$ref": "#/defs/A"}], "x") == [{"$ref": "#/defs/A"}]
