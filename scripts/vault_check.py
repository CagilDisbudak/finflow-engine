"""Verify the Vault override against the running stack (`make vault-up`, ADR-0013).

Vault katmanını çalışan sisteme karşı doğrular.

1. every service has its secret in Vault / her servisin gizli bilgisi Vault'ta
2. no service container gets a secret from compose (docker inspect: empty values)
3. a service token reads its own path and nothing else (403 for another service's secrets)
4. the database password in use is the one in Vault; ``--expect-rotated``: the compose default no longer works
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

import httpx
import psycopg

VAULT = os.getenv("VAULT_URL", "http://localhost:18200")
ROOT = os.getenv("VAULT_ROOT_TOKEN", "finflow-dev-root")
SERVICES = ("identity", "account", "payment", "orchestrator", "ledger", "fraud", "notification", "reporting", "gateway")
SECRET_KEYS = ("DATABASE_URL", "INTERNAL_API_TOKEN", "DJANGO_SECRET_KEY")
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{('  — ' + detail) if detail else ''}", flush=True)
    return ok


def read(path: str, token: str) -> httpx.Response:
    return httpx.get(f"{VAULT}/v1/secret/data/{path}", headers={"X-Vault-Token": token}, timeout=5)


def container_env(container: str) -> dict[str, str]:
    raw = subprocess.run(["docker", "inspect", container, "--format", "{{json .Config.Env}}"],
                         capture_output=True, text=True, check=True).stdout
    return dict(item.split("=", 1) for item in json.loads(raw))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expect-rotated", action="store_true")
    args = parser.parse_args()
    for svc in SERVICES:
        r = read(f"finflow/{svc}", ROOT)
        check(f"secret/finflow/{svc} exists", r.status_code == 200, str(r.status_code))
    for container in ("finflow-payment-1", "finflow-ledger-worker-1", "finflow-identity-1", "finflow-gateway-1"):
        env = container_env(container)
        leaked = [k for k in SECRET_KEYS if env.get(k)]
        check(f"{container}: no secret from compose", not leaked and "VAULT_SECRET_PATH" in env, f"leaked={leaked}")
    token = subprocess.run(["docker", "exec", "finflow-payment-1", "cat", "/vault-tokens/payment.token"],
                           capture_output=True, text=True, check=True).stdout.strip()
    check("payment's token reads its own secret", read("finflow/payment", token).status_code == 200)
    others = {svc: read(f"finflow/{svc}", token).status_code for svc in ("ledger", "identity", "gateway")}
    check("payment's token cannot read other services' secrets", set(others.values()) == {403}, str(others))
    db_url = read("finflow/payment", ROOT).json()["data"]["data"]["DATABASE_URL"]
    live = db_url.replace("postgresql+psycopg://", "postgresql://").replace("@postgres:", "@localhost:15432:", 1)
    live = live.replace(":15432:5432/", ":15432/")
    try:
        with psycopg.connect(live, connect_timeout=5) as conn:
            ok = conn.execute("select current_user").fetchone()[0] == "payment_svc"
    except psycopg.Error as exc:
        ok = False
        print(exc)
    check("the password in Vault opens payment's database", ok)
    if args.expect_rotated:
        default = "postgresql://payment_svc:payment-local-pw@localhost:15432/finflow_payment"
        try:
            psycopg.connect(default, connect_timeout=5).close()
            refused = False
        except psycopg.OperationalError:
            refused = True
        check("after rotation the compose default password is refused", refused)
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} Vault checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
