"""HTTP client used by scenarios to call the gateway's own public API.

Senaryoların gateway'in kendi herkese açık API'sini çağırmak için kullandığı HTTP istemcisi.

Scenarios deliberately go through the full public path (JWT check, rate limit, proxy, idempotency) exactly
like a real client would. A per-call client-side timeout is enforced with ``asyncio.timeout`` so that it
also works with in-process transports used in tests.
Senaryolar gerçek bir istemci gibi tüm herkese açık yolu kullanır; istemci tarafı zaman aşımı
``asyncio.timeout`` ile uygulanır.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx


class ClientTimeout(Exception):
    """The simulated client gave up waiting. / Simüle istemci beklemeyi bıraktı."""


class TransportFailure(Exception):
    """No HTTP response at all (connection refused / reset). / Hiç HTTP yanıtı alınamadı."""


@dataclass
class ApiResult:
    status: int
    body: Any
    headers: httpx.Headers
    elapsed_ms: float

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def error_code(self) -> str | None:
        if isinstance(self.body, dict) and isinstance(self.body.get("error"), dict):
            return self.body["error"].get("code")
        return None

    @property
    def replayed(self) -> bool:
        return self.headers.get("Idempotent-Replayed", "").lower() == "true"

    def describe(self) -> str:
        code = self.error_code
        return f"HTTP {self.status}" + (f" {code}" if code else "")


class SimulationClient:
    def __init__(
        self,
        base_url: str,
        *,
        correlation_id: str,
        transport: httpx.AsyncBaseTransport | None = None,
        default_timeout: float = 30.0,
        rate_limit_retries: int = 5,
        max_retry_wait: float = 60.0,
    ) -> None:
        self.correlation_id = correlation_id
        self.rate_limit_retries = rate_limit_retries
        self.max_retry_wait = max_retry_wait
        self.http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), transport=transport, timeout=default_timeout, trust_env=False
        )

    async def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        json: Any = None,
        params: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        timeout: float | None = None,
    ) -> ApiResult:
        headers = {"X-Correlation-ID": self.correlation_id, "Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        attempt = 0
        while True:
            started = time.perf_counter()
            try:
                if timeout is not None:
                    async with asyncio.timeout(timeout):
                        resp = await self.http.request(
                            method, path, headers=headers, json=json, params=params, timeout=timeout + 1.0
                        )
                else:
                    resp = await self.http.request(method, path, headers=headers, json=json, params=params)
            except (TimeoutError, httpx.TimeoutException) as exc:
                raise ClientTimeout(f"no response within {timeout}s") from exc
            except httpx.TransportError as exc:
                raise TransportFailure(f"{exc.__class__.__name__}: {exc}") from exc
            elapsed = round((time.perf_counter() - started) * 1000, 1)
            try:
                body: Any = resp.json()
            except ValueError:
                body = resp.text
            if resp.status_code == 429 and attempt < self.rate_limit_retries:
                # Respect the gateway's own rate limit instead of failing the scenario.
                # Senaryoyu bozmak yerine gateway hız sınırına uy.
                attempt += 1
                try:
                    wait = float(resp.headers.get("Retry-After", "1"))
                except ValueError:
                    wait = 1.0
                await asyncio.sleep(min(max(wait, 0.05), self.max_retry_wait))
                continue
            return ApiResult(resp.status_code, body, resp.headers, elapsed)

    async def aclose(self) -> None:
        await self.http.aclose()
