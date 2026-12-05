#!/bin/sh
# Ledger service entrypoint. Roles: api | worker | migrate.
# Defter servisi giriş noktası. Roller: api | worker | migrate.
set -eu

role="${1:-api}"
cd /app

case "$role" in
  api)
    alembic upgrade head
    exec uvicorn ledger_service.main:app \
      --host 0.0.0.0 \
      --port "${PORT:-8805}" \
      --workers "${WEB_CONCURRENCY:-2}" \
      --timeout-graceful-shutdown 20
    ;;
  worker)
    exec python -m ledger_service.worker
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    echo "unknown role: $role (expected api | worker | migrate)" >&2
    exit 64
    ;;
esac
