#!/bin/sh
# Runtime roles: api | worker | migrate. / Çalışma rolleri.
set -e
ROLE="${1:-api}"
case "$ROLE" in
  api)
    alembic upgrade head
    exec uvicorn notification_service.main:app --host 0.0.0.0 --port "${PORT:-8807}" \
      --workers "${WEB_CONCURRENCY:-2}" --timeout-graceful-shutdown 20
    ;;
  worker)
    exec python -m notification_service.worker
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
