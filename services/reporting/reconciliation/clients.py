"""Injectable internal-API clients for reconciliation (read-only). / Mutabakat için iç API istemcileri.

Production uses ``finflow_common.internal.InternalClient`` (circuit breaker + retries); tests inject fakes
that implement the same two methods (``get`` / ``request``).
Üretimde ``InternalClient`` kullanılır; testler aynı iki metodu uygulayan sahte istemciler enjekte eder.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol

from django.conf import settings

from finflow_common.internal import InternalClient


class InternalApi(Protocol):
    def get(self, path: str, params: dict[str, Any] | None = None) -> Any: ...

    def request(self, method: str, path: str, **kwargs: Any) -> Any: ...


@dataclass
class ServiceClients:
    """Clients for the services reconciliation reads from. / Mutabakatın okuduğu servis istemcileri."""

    account: InternalApi
    ledger: InternalApi
    payment: InternalApi
    orchestrator: InternalApi
    #: service name → client for ``GET /internal/v1/outbox/stats`` (every remote service).
    outbox: dict[str, InternalApi] = field(default_factory=dict)


def _client(url: str, name: str, attempts: int = 2) -> InternalClient:
    return InternalClient(url, settings.FINFLOW_INTERNAL_API_TOKEN, name=name, service=settings.SERVICE_NAME,
                          timeout=settings.INTERNAL_HTTP_TIMEOUT_SECONDS, attempts=attempts)


@lru_cache(maxsize=1)
def default_clients() -> ServiceClients:
    """Process-wide clients (keeps circuit-breaker state between runs). / Süreç genelinde istemciler."""
    account = _client(settings.ACCOUNT_SERVICE_URL, "account-internal")
    ledger = _client(settings.LEDGER_SERVICE_URL, "ledger-internal")
    payment = _client(settings.PAYMENT_SERVICE_URL, "payment-internal")
    orchestrator = _client(settings.ORCHESTRATOR_SERVICE_URL, "orchestrator-internal")
    return ServiceClients(
        account=account,
        ledger=ledger,
        payment=payment,
        orchestrator=orchestrator,
        outbox={
            "identity-service": _client(settings.IDENTITY_SERVICE_URL, "identity-internal"),
            "account-service": account,
            "payment-service": payment,
            "orchestrator-service": orchestrator,
            "ledger-service": ledger,
            "fraud-service": _client(settings.FRAUD_SERVICE_URL, "fraud-internal"),
            "notification-service": _client(settings.NOTIFICATION_SERVICE_URL, "notification-internal"),
        },
    )


@lru_cache(maxsize=1)
def orchestrator_stats_client() -> InternalClient:
    """Fast-failing client for dashboard saga stats. / Gösterge için hızlı başarısız olan istemci."""
    return InternalClient(settings.ORCHESTRATOR_SERVICE_URL, settings.FINFLOW_INTERNAL_API_TOKEN,
                          name="orchestrator-stats", service=settings.SERVICE_NAME, timeout=2.0, attempts=1)


def fetch_all_items(client: InternalApi, path: str, params: dict[str, Any] | None = None, *,
                    page_size: int = 100, max_pages: int = 1000) -> list[dict[str, Any]]:
    """Read every page of a list endpoint (``items``/``total_pages``); unpaginated lists work too.

    Bir liste uç noktasının tüm sayfalarını okur; sayfalanmamış listeler de desteklenir.
    """
    items: list[dict[str, Any]] = []
    page = 1
    while True:
        query = dict(params or {})
        query.update(page=page, page_size=page_size)
        data = client.get(path, params=query)
        if isinstance(data, list):
            return data
        batch = data.get("items") or []
        items.extend(batch)
        total_pages = data.get("total_pages")
        if total_pages is None and data.get("total") is not None:
            # Some lists only report ``total`` (e.g. ledger balances): derive the page count, otherwise only the
            # first page would be read. / Yalnızca ``total`` dönen listelerde sayfa sayısı hesaplanır.
            total_pages = -(-int(data["total"]) // page_size)
        if not total_pages or page >= int(total_pages) or not batch or page >= max_pages:
            return items
        page += 1
