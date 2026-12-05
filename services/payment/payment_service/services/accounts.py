"""Account resolution for request-time checks: local projection first, Account Service internal API second.

İstek anındaki kontroller için hesap çözümleme: önce yerel projeksiyon, sonra Hesap Servisi iç API'si.

The ``account_directory`` projection is eventually consistent (fed by ``account.created`` /
``account.status_changed``). A brand-new account may not be projected yet, so a miss falls back to
``GET /internal/v1/accounts/{id}`` or ``/internal/v1/accounts/by-number/{n}`` and the result is cached in
the projection. Balances are never checked here – the saga's fund reservation is authoritative.
Bakiye burada kontrol edilmez – saga'nın fon rezervasyonu belirleyicidir.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.orm import Session

from finflow_common.context import CORRELATION_HEADER, get_correlation_id
from finflow_common.errors import ApiError, ErrorCode
from finflow_common.events.schemas import AccountStatus, AccountType
from finflow_common.internal import InternalClient
from finflow_common.logging import get_logger
from finflow_common.resilience import CircuitOpenError, retry
from payment_service import SERVICE_NAME
from payment_service.domain.rules import normalize_account_number
from payment_service.models import AccountDirectoryEntry
from payment_service.repositories import AccountDirectoryRepository

log = get_logger(__name__)


@dataclass(frozen=True)
class AccountInfo:
    account_id: uuid.UUID
    customer_id: uuid.UUID
    account_number: str
    currency: str
    account_type: AccountType
    status: AccountStatus

    @property
    def is_active(self) -> bool:
        return self.status is AccountStatus.ACTIVE

    @classmethod
    def from_entry(cls, entry: AccountDirectoryEntry) -> AccountInfo:
        return cls(entry.account_id, entry.customer_id, entry.account_number, entry.currency,
                   AccountType(entry.account_type), AccountStatus(entry.status))

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> AccountInfo:
        return cls(
            account_id=uuid.UUID(str(data["account_id"])),
            customer_id=uuid.UUID(str(data["customer_id"])),
            account_number=normalize_account_number(str(data["account_number"])),
            currency=str(data["currency"]).upper(),
            account_type=AccountType(data["account_type"]),
            status=AccountStatus(data["status"]),
        )


class AccountServiceClient(InternalClient):
    """``InternalClient`` variant for lookups where ``404`` is a normal answer.

    ``404`` yanıtının normal kabul edildiği sorgular için ``InternalClient`` türevi.
    The base class retries every 4xx and counts it as a circuit-breaker failure (reported upstream);
    here only transport errors and 5xx are retried/counted, ``404`` means "no such account".
    """

    def __init__(self, base_url: str, token: str, *, timeout: float = 3.0, attempts: int = 3,
                 transport: httpx.BaseTransport | None = None, retry_base: float = 0.2) -> None:
        super().__init__(base_url, token, name="account-service", service=SERVICE_NAME, timeout=timeout,
                         attempts=attempts)
        self._transport = transport
        self._retry_base = retry_base

    def _get_response(self, path: str) -> httpx.Response:
        headers = {"X-Internal-Token": self.token, CORRELATION_HEADER: get_correlation_id()}

        def _do() -> httpx.Response:
            with httpx.Client(timeout=self.timeout, transport=self._transport) as client:
                resp = client.get(f"{self.base_url}{path}", headers=headers)
            if resp.status_code >= 500:
                raise httpx.HTTPStatusError("upstream error", request=resp.request, response=resp)
            return resp

        try:
            return self.breaker.call(lambda: retry(_do, attempts=self.attempts, base=self._retry_base,
                                                   retry_on=(httpx.TransportError, httpx.HTTPStatusError)))
        except CircuitOpenError as exc:
            raise ApiError(ErrorCode.CIRCUIT_OPEN, "Account Service circuit is open") from exc
        except httpx.HTTPError as exc:
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Account Service unavailable") from exc

    def fetch(self, path: str) -> dict[str, Any] | None:
        resp = self._get_response(path)
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            log.error("account_service_lookup_rejected", status=resp.status_code, path=path)
            raise ApiError(ErrorCode.SERVICE_UNAVAILABLE, "Account Service rejected the lookup")
        return resp.json()  # type: ignore[no-any-return]

    def account_by_id(self, account_id: uuid.UUID) -> AccountInfo | None:
        data = self.fetch(f"/internal/v1/accounts/{account_id}")
        return AccountInfo.from_api(data) if data else None

    def account_by_number(self, account_number: str) -> AccountInfo | None:
        data = self.fetch(f"/internal/v1/accounts/by-number/{account_number}")
        return AccountInfo.from_api(data) if data else None


class AccountResolver:
    """Resolve accounts inside the caller's transaction. / Hesapları çağıranın işlemi içinde çözer."""

    def __init__(self, client: AccountServiceClient | None) -> None:
        self.client = client

    def by_id(self, session: Session, account_id: uuid.UUID) -> AccountInfo | None:
        repo = AccountDirectoryRepository(session)
        entry = repo.get(account_id)
        if entry is not None:
            return AccountInfo.from_entry(entry)
        if self.client is None:
            return None
        info = self.client.account_by_id(account_id)
        if info is not None:
            self._cache(repo, info)
        return info

    def by_number(self, session: Session, account_number: str) -> AccountInfo | None:
        repo = AccountDirectoryRepository(session)
        entry = repo.get_by_number(account_number)
        if entry is not None:
            return AccountInfo.from_entry(entry)
        if self.client is None:
            return None
        info = self.client.account_by_number(account_number)
        if info is not None:
            self._cache(repo, info)
        return info

    @staticmethod
    def _cache(repo: AccountDirectoryRepository, info: AccountInfo) -> None:
        repo.cache_from_api(account_id=info.account_id, customer_id=info.customer_id,
                            account_number=info.account_number, currency=info.currency,
                            account_type=info.account_type.value, status=info.status.value)
