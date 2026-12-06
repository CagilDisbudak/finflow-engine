#!/bin/sh
# Ledger service entrypoint. Roles: api | worker | migrate.
# Defter servisi giriş noktası. Roller: api | worker | migrate.
set -eu


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
role="${1:-api}"
cd /app

# Shard 0 is DATABASE_URL; every extra shard in LEDGER_SHARDS gets the same schema (ADR-0015).
# Parça 0 DATABASE_URL'dir; LEDGER_SHARDS içindeki her ek parça aynı şemayı alır.
migrate_all() {
  alembic upgrade head
  echo "${LEDGER_SHARDS:-}" | tr ',' '\n' | while IFS='=' read -r shard url; do
    if [ -n "${url:-}" ]; then
      echo "migrating ledger shard $shard"
      DATABASE_URL="$url" alembic upgrade head
    fi
  done
}

case "$role" in
  api)
    migrate_all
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
    migrate_all
    ;;
  *)
    echo "unknown role: $role (expected api | worker | migrate)" >&2
    exit 64
    ;;
esac
