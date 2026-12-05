#!/bin/sh
# Runtime roles: api | worker | migrate | train. / Çalışma rolleri.
set -e
ROLE="${1:-api}"
case "$ROLE" in
  api)
    alembic upgrade head
    exec uvicorn fraud_service.main:app --host 0.0.0.0 --port "${PORT:-8806}" \
      --workers "${WEB_CONCURRENCY:-2}" --timeout-graceful-shutdown 20
    ;;
  worker)
    exec python -m fraud_service.worker
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  train)
    exec python -m fraud_service.ml.train
    ;;
  *)
    exec "$@"
    ;;
esac
