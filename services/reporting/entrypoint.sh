#!/bin/sh
# Runtime roles / Çalışma rolleri: api | worker | celery | migrate
set -e


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
ROLE="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$ROLE" in
  api)
    python manage.py migrate --noinput
    exec gunicorn reporting_service.wsgi:application -b "0.0.0.0:${PORT:-8808}" -w "${WEB_CONCURRENCY:-3}" \
      --graceful-timeout 20 --timeout 60 --access-logfile - "$@"
    ;;
  worker)
    # First start only: build the event-sourced account streams from the retained event log (idempotent).
    # Yalnızca ilk açılışta: olay kaynaklı hesap akışlarını saklanan olay günlüğünden oluştur (idempotent).
    python manage.py account_streams backfill --if-empty
    exec python manage.py run_worker "$@"
    ;;
  celery)
    exec celery -A reporting_service.celery_app worker -B -l "${CELERY_LOG_LEVEL:-info}" --concurrency 2 \
      --schedule /tmp/celerybeat-schedule "$@"
    ;;
  migrate)
    exec python manage.py migrate --noinput "$@"
    ;;
  *)
    exec "$ROLE" "$@"
    ;;
esac
