#!/bin/sh
# Runtime roles / Çalışma rolleri: api | worker | celery | migrate
set -e

ROLE="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$ROLE" in
  api)
    python manage.py migrate --noinput
    exec gunicorn reporting_service.wsgi:application -b "0.0.0.0:${PORT:-8808}" -w "${WEB_CONCURRENCY:-3}" \
      --graceful-timeout 20 --timeout 60 --access-logfile - "$@"
    ;;
  worker)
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
