"""Ledger shards: one database per shard, tenants mapped to shards (ADR-0015).

Defter parçaları: parça başına bir veritabanı, kiracılar parçalara eşlenir (ADR-0015).

Shard 0 is ``DATABASE_URL`` and also holds everything that is not per shard: the outbox/inbox, the FX revaluation
runs and the account → shard directory. ``LEDGER_SHARDS`` adds shards, ``TENANT_SHARDS`` maps tenants to them.
Without ``LEDGER_SHARDS`` the ledger is a single shard and behaves exactly as before.
Parça 0 ``DATABASE_URL``'dir ve parça başına olmayan her şeyi tutar (outbox/inbox, kur değerlemeleri, dizin).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from ledger_service import db
from ledger_service.config import get_settings
from ledger_service.models import LedgerAccountShard

DEFAULT_TENANT = "finflow"


def _pairs(raw: str) -> dict[str, str]:
    return {k.strip(): v.strip() for k, v in (item.split("=", 1) for item in raw.split(",") if "=" in item)}


class ShardRegistry:
    def __init__(self, urls: dict[int, str] | None = None, tenants: dict[str, int] | None = None) -> None:
        settings = get_settings()
        if urls is None:
            urls = {int(k): v for k, v in _pairs(settings.ledger_shards).items()}
        if tenants is None:
            tenants = {k: int(v) for k, v in _pairs(settings.tenant_shards).items()}
        self.factories: dict[int, sessionmaker[Session]] = {0: db.SessionLocal}
        for shard, url in sorted(urls.items()):
            if shard != 0:
                self.factories[shard] = sessionmaker(bind=db.make_engine(url), expire_on_commit=False)
        unknown = {t: s for t, s in tenants.items() if s not in self.factories}
        if unknown:
            raise ValueError(f"TENANT_SHARDS points at unknown shards: {unknown}")
        self.tenants = tenants
        self._directory: dict[str, int] = {}

    @property
    def ids(self) -> list[int]:
        return sorted(self.factories)

    @property
    def sharded(self) -> bool:
        return len(self.factories) > 1

    def factory(self, shard: int) -> sessionmaker[Session]:
        return self.factories[shard]

    def tenant_shard(self, tenant: str | None) -> int:
        return self.tenants.get(tenant or DEFAULT_TENANT, 0)

    # ---------------------------------------------------------------------------------------- directory
    def shard_of(self, session: Session, account_ref: str) -> int:
        """Shard of a customer account (shard-0 session). Unknown accounts → 0, where posting then reports them.

        Müşteri hesabının parçası; bilinmeyen hesap → 0 (kayıt orada bilinmeyen hesabı bildirir)."""
        if not self.sharded or account_ref.startswith("SYSTEM:"):
            return 0
        if account_ref not in self._directory:
            found = session.execute(select(LedgerAccountShard.shard)
                                    .where(LedgerAccountShard.account_ref == account_ref)).scalar()
            if found is None:
                return 0  # not cached: account.created may still be on its way / önbelleğe alınmaz
            self._directory[account_ref] = found  # assignments never change / atamalar değişmez
        return self._directory[account_ref]

    @staticmethod
    def remember(session: Session, account_ref: str, shard: int, tenant: str) -> None:
        session.execute(insert(LedgerAccountShard).values(account_ref=account_ref, shard=shard, tenant=tenant)
                        .on_conflict_do_nothing(index_elements=["account_ref"]))

    @contextmanager
    def read_sessions(self) -> Iterator[dict[int, Session]]:
        """One read session per shard. / Parça başına bir okuma oturumu."""
        with ExitStack() as stack:
            yield {shard: stack.enter_context(factory()) for shard, factory in sorted(self.factories.items())}


_registry: ShardRegistry | None = None


def registry() -> ShardRegistry:
    global _registry
    if _registry is None:
        _registry = ShardRegistry()
    return _registry


def configure(urls: dict[int, str], tenants: dict[str, int]) -> ShardRegistry:
    """Replace the registry (tests, tools). / Kayıt defterini değiştirir (testler, araçlar)."""
    global _registry
    _registry = ShardRegistry(urls, tenants)
    return _registry
