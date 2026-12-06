#!/bin/sh
# Runtime roles: api | worker | migrate. / Çalışma rolleri: api | worker | migrate.
set -e


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
role="${1:-api}"
case "$role" in
  api)
    python manage.py migrate --noinput
    exec gunicorn account_service.wsgi:application \
      -b "0.0.0.0:${PORT:-8802}" \
      -w "${WEB_CONCURRENCY:-3}" \
      --graceful-timeout 20 \
      --access-logfile -
    ;;
  worker)
    exec python manage.py run_worker
    ;;
  migrate)
    exec python manage.py migrate --noinput
    ;;
  *)
    exec "$@"
    ;;
esac
