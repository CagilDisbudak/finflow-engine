#!/bin/sh
# Runtime roles: api | worker | migrate. / Çalışma rolleri: api | worker | migrate.
set -e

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
