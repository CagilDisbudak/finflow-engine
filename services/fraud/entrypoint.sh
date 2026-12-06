#!/bin/sh
# Runtime roles: api | worker | migrate | train. / Çalışma rolleri.
set -e

# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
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
