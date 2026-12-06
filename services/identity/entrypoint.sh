#!/bin/sh
# Identity service entrypoint. Roles: api | worker | migrate | seed | manage <args>
# Kimlik servisi giriş noktası. Roller: api | worker | migrate | seed | manage <argümanlar>
set -eu


# Secrets from Vault when configured: the service's own token reads only its own path (ADR-0013).
# Vault yapılandırılmışsa gizli bilgiler Vault'tan; servis jetonu yalnızca kendi yolunu okur.
if [ -n "${VAULT_ADDR:-}" ]; then
  secrets="$(python -m finflow_common.vault env)" || exit 1
  eval "$secrets"
fi
role="${1:-api}"
[ "$#" -gt 0 ] && shift

PORT="${PORT:-8801}"

# Optional demo seeding (SEED_DEMO_DATA=true); the password always comes from DEMO_USER_PASSWORD.
# İsteğe bağlı demo verisi; parola her zaman DEMO_USER_PASSWORD ortam değişkeninden gelir.
seed_if_requested() {
  if [ "${SEED_DEMO_DATA:-false}" = "true" ]; then
    if [ -n "${DEMO_USER_PASSWORD:-}" ]; then
      python manage.py seed_staff
    else
      echo "SEED_DEMO_DATA=true but DEMO_USER_PASSWORD is not set: skipping seed_staff" >&2
    fi
  fi
}

case "$role" in
  api)
    python manage.py migrate --noinput
    seed_if_requested
    exec gunicorn identity_service.wsgi:application \
      -b "0.0.0.0:${PORT}" \
      -w "${WEB_CONCURRENCY:-3}" \
      --graceful-timeout 20 \
      --access-logfile -
    ;;
  worker)
    exec python manage.py run_worker
    ;;
  migrate)
    python manage.py migrate --noinput
    seed_if_requested
    ;;
  seed)
    exec python manage.py seed_staff "$@"
    ;;
  manage)
    exec python manage.py "$@"
    ;;
  *)
    exec "$role" "$@"
    ;;
esac
