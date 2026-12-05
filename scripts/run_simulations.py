"""Run every failure-simulation scenario through the gateway and print verdicts.

Tüm hata simülasyonu senaryolarını gateway üzerinden çalıştırır ve sonuçları yazdırır.
    .venv/bin/python scripts/run_simulations.py [scenario-id ...]
"""

from __future__ import annotations

import os
import sys
import time

import httpx

API = os.getenv("GATEWAY_URL", "http://localhost:8800").rstrip("/") + "/api/v1"
PASSWORD = os.getenv("DEMO_USER_PASSWORD", "Demo!Pass2026")


def main(selected: list[str]) -> int:
    token = httpx.post(
        f"{API}/auth/login", json={"email": "admin@finflow.local", "password": PASSWORD}, timeout=30
    ).json()["tokens"]["access"]
    h = {"Authorization": f"Bearer {token}"}
    c = httpx.Client(timeout=30, headers=h)
    scenarios = [s["id"] for s in c.get(f"{API}/admin/simulations").json()["scenarios"]]
    failures = 0
    for sid in selected or scenarios:
        started = time.time()
        r = c.post(f"{API}/admin/simulations/{sid}/run")
        if r.status_code != 202:
            print(f"ERROR {sid}: {r.status_code} {r.text[:200]}")
            failures += 1
            continue
        run_id = r.json()["run_id"]
        while True:
            run = c.get(f"{API}/admin/simulations/runs/{run_id}").json()
            if run["status"] != "RUNNING":
                break
            time.sleep(2)
        took = time.time() - started
        print(f"{run['status']:7} {sid:28} {took:6.1f}s")
        if run["status"] != "PASSED":
            failures += 1
            for step in run.get("steps", [])[-6:]:
                print(f"         · [{step.get('status')}] {step.get('message')}")
            print(f"         verification: {run.get('verification')}")
    print(f"\n{len(selected or scenarios) - failures}/{len(selected or scenarios)} scenarios passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
