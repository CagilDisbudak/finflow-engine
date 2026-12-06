#!/bin/sh
# Payment Service entrypoint. Roles: api | worker | celery | migrate.
# Ödeme servisi giriş noktası. Roller: api | worker | celery | migrate.
set -eu


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
role="${1:-api}"
if [ "$#" -gt 0 ]; then
  shift
fi

case "$role" in
  api)
    # Migrations take a PostgreSQL advisory lock (see alembic/env.py), so parallel replicas are safe.
    alembic upgrade head
    exec uvicorn payment_service.main:app \
      --host 0.0.0.0 \
      --port "${PORT:-8803}" \
      --workers "${WEB_CONCURRENCY:-2}" \
      --timeout-graceful-shutdown 20
    ;;
  worker)
    # Kafka consumers + transactional outbox relay. / Kafka tüketicileri + outbox relay.
    exec python -m payment_service.worker
    ;;
  celery)
    # Celery worker with embedded beat: scheduled transfers (15 s) and idempotency purge (hourly).
    exec celery -A payment_service.celery_app worker -B -l info --concurrency 2
    ;;
  migrate)
    exec alembic upgrade head
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
