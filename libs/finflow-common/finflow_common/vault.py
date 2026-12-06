"""Secrets from HashiCorp Vault (KV v2) instead of environment variables (ADR-0013).

Gizli bilgiler ortam değişkenleri yerine HashiCorp Vault'tan (KV v2) okunur (ADR-0013).

Runtime (every service entrypoint, when ``VAULT_ADDR`` is set)::

    secrets="$(python -m finflow_common.vault env)" || exit 1; eval "$secrets"

reads ``secret/data/<VAULT_SECRET_PATH>`` with the service's own token (``VAULT_TOKEN_FILE``, policy: read its own
path only) and exports every key as an environment variable – the process never gets the secret from compose.

Operations (``vault-init`` job / ``make vault-rotate``)::

    python -m finflow_common.vault bootstrap   # seed secrets (only missing ones), policies, one token per service
    python -m finflow_common.vault rotate      # new DB passwords (ALTER ROLE) + new internal token, written to Vault

Çalışma anı: servis kendi jetonuyla (yalnızca kendi yolunu okuyabilir) ``secret/finflow/<servis>``'i okur ve
anahtarları ortam değişkeni olarak dışa aktarır. İşletim: ``bootstrap`` eksik gizli bilgileri, politikaları ve servis
başına jetonu oluşturur; ``rotate`` veritabanı parolalarını ve iç jetonu yeniler.
"""

from __future__ import annotations

import argparse
import os
import secrets
import shlex
import sys
import time
from pathlib import Path
from typing import Any

import httpx

DJANGO = {"identity", "account", "reporting"}
DATABASE_SERVICES = ("identity", "account", "payment", "orchestrator", "ledger", "fraud", "notification", "reporting")
SERVICES = (*DATABASE_SERVICES, "gateway")
SQLALCHEMY = {"payment", "orchestrator", "ledger", "fraud", "notification"}


class Vault:
    def __init__(self, addr: str, token: str, timeout: float = 5.0) -> None:
        self.addr = addr.rstrip("/")
        self.http = httpx.Client(timeout=timeout, headers={"X-Vault-Token": token})

    def wait(self, attempts: int = 30) -> None:
        for i in range(attempts):
            try:
                r = self.http.get(f"{self.addr}/v1/sys/health")
                if r.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            if i == attempts - 1:
                raise RuntimeError(f"Vault at {self.addr} is not ready")
            time.sleep(2)

    def read(self, path: str) -> dict[str, str] | None:
        r = self.http.get(f"{self.addr}/v1/secret/data/{path}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return dict(r.json()["data"]["data"])

    def write(self, path: str, data: dict[str, str]) -> None:
        self.http.post(f"{self.addr}/v1/secret/data/{path}", json={"data": data}).raise_for_status()

    def policy(self, name: str, hcl: str) -> None:
        self.http.put(f"{self.addr}/v1/sys/policies/acl/{name}", json={"policy": hcl}).raise_for_status()

    def token(self, policy: str, display_name: str) -> str:
        r = self.http.post(f"{self.addr}/v1/auth/token/create-orphan", json={
            "policies": [policy], "display_name": display_name, "period": "768h", "renewable": True})
        r.raise_for_status()
        return str(r.json()["auth"]["client_token"])


# ---------------------------------------------------------------------------------------------- runtime
def export_lines(data: dict[str, str]) -> str:
    """``export KEY='value'`` lines, shell-quoted (values may contain $, quotes, newlines)."""
    return "\n".join(f"export {key}={shlex.quote(value)}" for key, value in sorted(data.items())
                     if key.isidentifier() and key.upper() == key)


def runtime_env() -> str:
    addr = os.environ["VAULT_ADDR"]
    token_file = os.getenv("VAULT_TOKEN_FILE", "")
    token = Path(token_file).read_text().strip() if token_file else os.getenv("VAULT_TOKEN", "")
    path = os.environ["VAULT_SECRET_PATH"]
    vault = Vault(addr, token)
    vault.wait()
    data = vault.read(path)
    if data is None:
        raise RuntimeError(f"no secret at secret/{path}")
    print(f"vault: loaded {len(data)} secret(s) from secret/{path}", file=sys.stderr)
    return export_lines(data)


# ------------------------------------------------------------------------------------------- operations
def _db_url(service: str, password: str, host: str) -> str:
    scheme = "postgresql+psycopg" if service in SQLALCHEMY else "postgresql"
    return f"{scheme}://{service}_svc:{password}@{host}:5432/finflow_{service}"


def _with_shards(service: str, data: dict[str, str], password: str, host: str) -> dict[str, str]:
    """The ledger's extra shard uses the same role (ADR-0015). / Defterin ek parçası aynı rolü kullanır."""
    if service == "ledger":
        data["LEDGER_SHARDS"] = "1=" + _db_url(service, password, host).replace("/finflow_ledger", "/finflow_ledger_s1")
    return data


def _seed_from_env(service: str, internal_token: str) -> dict[str, str]:
    """First secrets = the values the stack already runs with (passwords created by the Postgres init script)."""
    data = {"INTERNAL_API_TOKEN": internal_token}
    if service in DATABASE_SERVICES:
        password = os.getenv(f"{service.upper()}_DB_PASSWORD", f"{service}-local-pw")
        host = os.getenv("CDC_PG_HOST", "postgres")
        data["DATABASE_URL"] = _db_url(service, password, host)
        _with_shards(service, data, password, host)
    if service in DJANGO:
        data["DJANGO_SECRET_KEY"] = os.getenv(f"{service.upper()}_SECRET_KEY", secrets.token_urlsafe(48))
    return data


def bootstrap(vault: Vault, tokens_dir: Path) -> list[str]:
    created = []
    internal = os.getenv("INTERNAL_API_TOKEN", "local-internal-token-change-me")
    for service in SERVICES:
        path = f"finflow/{service}"
        if vault.read(path) is None:
            vault.write(path, _seed_from_env(service, internal))
            created.append(path)
        vault.policy(f"finflow-{service}", f'path "secret/data/{path}" {{ capabilities = ["read"] }}\n')
        token_path = tokens_dir / f"{service}.token"
        if not token_path.exists():
            token_path.write_text(vault.token(f"finflow-{service}", f"finflow-{service}"))
            token_path.chmod(0o444)  # the services run as uid 10001 / servisler uid 10001 ile çalışır
    return created


def rotate(vault: Vault, *, restore: bool = False) -> dict[str, Any]:
    """New DB passwords (ALTER ROLE) and a new internal token for every service; ``restore`` puts back the compose
    defaults (to leave the Vault override). / Parolaları yeniler; ``restore`` compose varsayılanlarına döndürür."""
    import psycopg
    from psycopg import sql

    host = os.getenv("CDC_PG_HOST", "postgres")
    user, password_ = os.getenv("POSTGRES_USER", "finflow"), os.getenv("POSTGRES_PASSWORD", "finflow")
    admin = f"postgresql://{user}:{password_}@{host}:5432/postgres"
    default_token = os.getenv("INTERNAL_API_TOKEN", "local-internal-token-change-me")
    internal = default_token if restore else secrets.token_urlsafe(32)
    rotated = []
    with psycopg.connect(admin, autocommit=True) as conn:
        for service in SERVICES:
            data = vault.read(f"finflow/{service}") or {}
            data["INTERNAL_API_TOKEN"] = internal
            if service in DATABASE_SERVICES:
                default_password = os.getenv(f"{service.upper()}_DB_PASSWORD", f"{service}-local-pw")
                password = default_password if restore else secrets.token_urlsafe(24)
                # Utility statements take no bind parameters → a quoted literal. / Literal olarak verilir.
                conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(f"{service}_svc"),
                                                                        sql.Literal(password)))
                data["DATABASE_URL"] = _db_url(service, password, host)
                _with_shards(service, data, password, host)
                rotated.append(service)
            vault.write(f"finflow/{service}", data)
    return {"database_roles": rotated, "internal_token": "restored" if restore else "rotated"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["env", "bootstrap", "rotate", "restore"])
    parser.add_argument("--tokens-dir", default=os.getenv("VAULT_TOKENS_DIR", "/vault-tokens"))
    args = parser.parse_args(argv)
    if args.action == "env":
        print(runtime_env())
        return 0
    vault = Vault(os.environ["VAULT_ADDR"], os.environ["VAULT_TOKEN"])
    vault.wait()
    if args.action == "bootstrap":
        created = bootstrap(vault, Path(args.tokens_dir))
        print(f"vault bootstrap: {len(created)} secret(s) seeded, policies and tokens for {len(SERVICES)} services")
    else:
        print(f"vault {args.action}: {rotate(vault, restore=args.action == 'restore')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
