"""Internal service-to-service HTTP client with circuit breaker and retries.

Devre kesici ve yeniden deneme destekli servisler arası HTTP istemcisi.
Only used for read-side internal APIs (e.g. reconciliation); money movement goes through Kafka sagas.
Yalnızca okuma amaçlı iç API'ler için kullanılır; para hareketi Kafka sagaları üzerinden yapılır.
"""

from __future__ import annotations

from typing import Any

import httpx

from finflow_common.context import CORRELATION_HEADER, get_correlation_id
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.resilience import CircuitBreaker, CircuitOpenError, retry


class UpstreamClientError(Exception):
    """A 4xx answer from an internal API: a real answer, not an outage (no retry, no breaker failure)."""

    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"upstream returned {status}")
        self.status = status
        self.body = body


class InternalClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        name: str,
        service: str = "finflow",
        timeout: float = 5.0,
        attempts: int = 3,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout
        self.attempts = attempts
        self.transport = transport
        self.breaker = CircuitBreaker(name, service=service, failure_threshold=5, recovery_timeout=15)

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        return self.request("GET", path, params=params)

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        """Call an internal endpoint. 4xx → ``ApiError`` (404 → NOT_FOUND) without retry; 5xx/transport
        errors are retried with backoff and count towards the circuit breaker.

        4xx yanıtları kesinti sayılmaz; yalnızca 5xx ve bağlantı hataları yeniden denenir.
        """
        headers = {"X-Internal-Token": self.token, CORRELATION_HEADER: get_correlation_id()}
        client_error: list[UpstreamClientError] = []

        def _do() -> Any:
            with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                resp = client.request(method, f"{self.base_url}{path}", headers=headers, **kwargs)
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError("upstream error", request=resp.request, response=resp)
            if resp.status_code >= 400:
                try:
                    body = resp.json()
                except ValueError:
                    body = resp.text
                client_error.append(UpstreamClientError(resp.status_code, body))
                return None
            return resp.json()

        try:
            result = self.breaker.call(
                lambda: retry(_do, attempts=self.attempts, retry_on=(httpx.TransportError, httpx.HTTPStatusError))
            )
        except CircuitOpenError as exc:
            raise ApiError(ErrorCode.CIRCUIT_OPEN, f"{self.breaker.name} circuit is open") from exc
        except httpx.HTTPError as exc:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, f"{self.breaker.name} unavailable: {exc}") from exc
        if client_error:
            err = client_error[0]
            if err.status == 404:
                raise ApiError(ErrorCode.NOT_FOUND, f"{self.breaker.name}: not found") from err
            raise ApiError(
                ErrorCode.PERMISSION_DENIED if err.status in (401, 403) else ErrorCode.BUSINESS_RULE_VIOLATION,
                f"{self.breaker.name} rejected the request ({err.status})",
                details={"upstream_status": err.status},
            ) from err
        return result
