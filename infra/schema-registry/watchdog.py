"""Run Karapace and exit when it stays unready, so the container restart policy brings it back.

Karapace'i çalıştırır; uzun süre hazır olmazsa çıkar, böylece konteyner yeniden başlatma politikası onu geri getirir.

Karapace 6.2 does not always recover after the broker stalls (heartbeat timeouts → its schema reader leaves the
group and `schema_registry_ready` stays false). Docker does not restart an *unhealthy* container, so this wrapper
does: after the start-up grace period, `UNREADY_LIMIT` seconds without readiness end the process.
Karapace 6.2 broker takıldıktan sonra her zaman toparlanmıyor; Docker sağlıksız konteyneri yeniden başlatmaz, bu
sarmalayıcı başlatır.
"""

import json
import os
import signal
import subprocess
import sys
import time
import urllib.request

GRACE = int(os.getenv("WATCHDOG_GRACE_SECONDS", "120"))  # before readiness is enforced / zorunluluktan önce
UNREADY_LIMIT = int(os.getenv("WATCHDOG_UNREADY_SECONDS", "90"))
INTERVAL = int(os.getenv("WATCHDOG_INTERVAL_SECONDS", "10"))
URL = "http://localhost:8081/_health"


def ready() -> bool:
    try:
        with urllib.request.urlopen(URL, timeout=3) as r:
            status = json.load(r).get("status", {})
        return bool(status.get("schema_registry_ready") and status.get("schema_registry_primary_url"))
    except Exception:
        return False


def main() -> int:
    proc = subprocess.Popen([sys.executable, "-m", "karapace"])
    signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
    started = last_ready = time.monotonic()
    while proc.poll() is None:
        time.sleep(INTERVAL)
        now = time.monotonic()
        if ready():
            last_ready = now
        elif now - started > GRACE and now - last_ready > UNREADY_LIMIT:
            print(f"watchdog: registry not ready for {UNREADY_LIMIT}s – restarting", file=sys.stderr, flush=True)
            proc.terminate()
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                proc.kill()
            return 1
    return proc.returncode or 0


if __name__ == "__main__":
    sys.exit(main())
