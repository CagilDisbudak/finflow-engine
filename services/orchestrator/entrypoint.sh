#!/bin/sh
# Transaction Orchestrator entrypoint. Roles: api | worker | migrate.
# İşlem Orkestratörü giriş noktası. Roller: api | worker | migrate.
set -eu

role="${1:-api}"
cd /app

case "$role" in
  api)
    alembic upgrade head
    exec uvicorn orchestrator_service.main:app \
      --host 0.0.0.0 \
      --port "${PORT:-8804}" \
      --workers "${WEB_CONCURRENCY:-2}" \
      --timeout-graceful-shutdown 20
    ;;
  worker)
    exec python -m orchestrator_service.worker
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    echo "unknown role: $role (expected api | worker | migrate)" >&2
    exit 64
    ;;
esac
