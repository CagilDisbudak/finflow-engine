"""Aggregated OpenAPI document and Swagger UI. / Birleştirilmiş OpenAPI belgesi ve Swagger arayüzü.

Every upstream serves ``/openapi.json``. The gateway fetches them in parallel, keeps only the paths it
actually routes to that service (so ``/internal/*`` and probes never appear), prefixes component names
with the service name (``payment_PaymentOut``) and rewrites every ``$ref`` accordingly, so two services can
both define e.g. ``ErrorBody`` without clashing. All non-public operations use one ``bearerAuth`` scheme.
Her servis ``/openapi.json`` sunar; gateway bunları paralel çeker, yalnızca o servise yönlendirdiği yolları
tutar, bileşen adlarına servis önekini ekler ve tüm ``$ref`` referanslarını yeniden yazar.
"""

from __future__ import annotations

import asyncio
import copy
import time
from collections.abc import Callable
from typing import Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, Query
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from finflow_common.errors import ApiError, ErrorCode, NotFound

from gateway_service import routing
from gateway_service.config import GatewaySettings
from gateway_service.deps import get_runtime
from gateway_service.upstreams import UpstreamRegistry

HTTP_METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
COMPONENT_REF = "#/components/"
BEARER = {
    "bearerAuth": {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": "Access token from POST /api/v1/auth/login",
    }
}


def _rename_ref(ref: str, prefix: str) -> str:
    parts = ref.split("/", 3)  # ['#', 'components', '<section>', '<name>']
    if len(parts) != 4:
        return ref
    return f"#/components/{parts[2]}/{prefix}_{parts[3]}"


def prefix_refs(node: Any, prefix: str) -> Any:
    """Rewrite ``$ref`` (and discriminator mappings) to prefixed component names."""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str) and value.startswith(COMPONENT_REF):
                out[key] = _rename_ref(value, prefix)
            elif key == "mapping" and isinstance(value, dict):
                out[key] = {
                    mk: _rename_ref(mv, prefix)
                    if isinstance(mv, str) and mv.startswith(COMPONENT_REF)
                    else prefix_refs(mv, prefix)
                    for mk, mv in value.items()
                }
            else:
                out[key] = prefix_refs(value, prefix)
        return out
    if isinstance(node, list):
        return [prefix_refs(item, prefix) for item in node]
    return node


def merge_specs(sources: list[tuple[str, dict[str, Any] | None, str | None]], *, version: str) -> dict[str, Any]:
    """Merge ``(service, spec or None, error)`` tuples into one OpenAPI 3.1 document."""
    merged: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {
            "title": "FinFlow API (aggregated)",
            "version": version,
            "description": "Educational banking simulation – no real money. All routes are served through the "
            "API gateway.\n\nEğitim amaçlı bankacılık simülasyonu – gerçek para yoktur. Tüm rotalar "
            "API gateway üzerinden sunulur.",
        },
        "servers": [{"url": "/"}],
        "paths": {},
        "components": {"securitySchemes": copy.deepcopy(BEARER)},
        "security": [{"bearerAuth": []}],
        "tags": [],
        "x-finflow-services": [],
    }
    for name, spec, error in sources:
        if spec is None:
            merged["x-finflow-services"].append({"name": name, "status": "unavailable", "error": error})
            continue
        spec = prefix_refs(spec, name)
        for section, components in (spec.get("components") or {}).items():
            if section == "securitySchemes" or not isinstance(components, dict):
                continue
            target = merged["components"].setdefault(section, {})
            for comp_name, comp in components.items():
                target[f"{name}_{comp_name}"] = comp
        expected = routing.GATEWAY if name == routing.GATEWAY else name
        included, skipped, conflicts = 0, 0, []
        for path, item in (spec.get("paths") or {}).items():
            if routing.resolve(path) != expected or routing.is_internal(path):
                skipped += 1
                continue
            if path in merged["paths"]:
                conflicts.append(path)
                continue
            new_item: dict[str, Any] = {}
            for key, op in (item or {}).items():
                if key in HTTP_METHODS and isinstance(op, dict):
                    op = dict(op)
                    if op.get("operationId"):
                        op["operationId"] = f"{name}_{op['operationId']}"
                    if not op.get("tags"):
                        op["tags"] = [name]
                    op["security"] = [] if routing.is_public(path) else [{"bearerAuth": []}]
                    included += 1
                new_item[key] = op
            merged["paths"][path] = new_item
        merged["tags"].append({"name": name, "description": (spec.get("info") or {}).get("title", name)})
        merged["x-finflow-services"].append(
            {"name": name, "status": "ok", "operations": included, "skipped_paths": skipped, "conflicts": conflicts}
        )
    return merged


class OpenApiAggregator:
    def __init__(
        self,
        http: httpx.AsyncClient,
        registry: UpstreamRegistry,
        settings: GatewaySettings,
        gateway_spec: Callable[[], dict[str, Any]],
    ) -> None:
        self.http = http
        self.registry = registry
        self.settings = settings
        self.gateway_spec = gateway_spec
        self._cache: tuple[float, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def fetch(self, name: str) -> tuple[dict[str, Any] | None, str | None]:
        upstream = self.registry.get(name)
        if upstream is None:
            return None, "unknown service"
        try:
            resp = await self.http.get(
                f"{upstream.base_url}/openapi.json",
                headers={"Accept": "application/vnd.oai.openapi+json, application/json"},
                timeout=self.settings.openapi_timeout_seconds,
            )
            if resp.status_code != 200:
                return None, f"HTTP {resp.status_code}"
            spec = resp.json()
            if not isinstance(spec, dict) or "paths" not in spec:
                return None, "not an OpenAPI document"
            return spec, None
        except (httpx.HTTPError, ValueError) as exc:
            return None, exc.__class__.__name__

    async def merged(self, refresh: bool = False) -> dict[str, Any]:
        async with self._lock:
            now = time.monotonic()
            if not refresh and self._cache and now - self._cache[0] < self.settings.openapi_cache_seconds:
                return self._cache[1]
            names = self.registry.names()
            results = await asyncio.gather(*(self.fetch(n) for n in names))
            sources: list[tuple[str, dict[str, Any] | None, str | None]] = [
                (routing.GATEWAY, self.gateway_spec(), None)
            ]
            sources += [(n, spec, err) for n, (spec, err) in zip(names, results, strict=True)]
            doc = merge_specs(sources, version=self.settings.app_version)
            self._cache = (now, doc)
            return doc

    async def service_spec(self, name: str) -> dict[str, Any]:
        if self.registry.get(name) is None:
            raise NotFound("Service")
        spec, error = await self.fetch(name)
        if spec is None:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, f"OpenAPI of {name} unavailable: {error}")
        spec = dict(spec)
        spec["paths"] = {
            p: item
            for p, item in (spec.get("paths") or {}).items()
            if routing.resolve(p) == name and not routing.is_internal(p)
        }
        return spec


def build_gateway_spec(app: FastAPI, version: str) -> Callable[[], dict[str, Any]]:
    cached: dict[str, Any] = {}

    def _spec() -> dict[str, Any]:
        if "spec" not in cached:
            cached["spec"] = get_openapi(title="FinFlow API Gateway", version=version, routes=app.routes)
        return cached["spec"]

    return _spec


router = APIRouter(tags=["docs"])


@router.get("/openapi.json", include_in_schema=False)
async def aggregated_openapi(refresh: bool = Query(False), runtime: Any = Depends(get_runtime)) -> JSONResponse:
    return JSONResponse(await runtime.openapi.merged(refresh=refresh))


@router.get("/api/v1/docs", include_in_schema=False)
async def docs_ui() -> HTMLResponse:
    return get_swagger_ui_html(openapi_url="/openapi.json", title="FinFlow API – Swagger UI")


@router.get("/api/v1/docs/{service}", include_in_schema=False)
async def service_docs_ui(service: str, runtime: Any = Depends(get_runtime)) -> HTMLResponse:
    if runtime.registry.get(service) is None:
        raise NotFound("Service")
    return get_swagger_ui_html(
        openapi_url=f"/api/v1/docs/{service}/openapi.json", title=f"FinFlow {service} API – Swagger UI"
    )


@router.get("/api/v1/docs/{service}/openapi.json", include_in_schema=False)
async def service_openapi(service: str, runtime: Any = Depends(get_runtime)) -> JSONResponse:
    return JSONResponse(await runtime.openapi.service_spec(service))
