#!/bin/sh
# FinFlow API Gateway entrypoint. Only the "api" role exists: the gateway has no database, no Kafka
# consumers and no outbox. / Yalnızca "api" rolü vardır: gateway'in veritabanı, Kafka tüketicisi ve outbox'ı yoktur.
set -eu


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
ROLE="${1:-api}"

case "$ROLE" in
  api)
    exec uvicorn gateway_service.main:app \
      --host 0.0.0.0 \
      --port "${PORT:-8800}" \
      --workers "${WEB_CONCURRENCY:-2}" \
      --timeout-graceful-shutdown 20 \
      --no-access-log
    ;;
  *)
    echo "gateway: unsupported role '$ROLE' (only 'api' is available) / desteklenmeyen rol" >&2
    exit 64
    ;;
esac
