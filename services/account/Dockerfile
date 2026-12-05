# Account service image (build context = repository root).
# Hesap servisi imajı (derleme bağlamı = depo kökü).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY libs/finflow-common /opt/finflow-common
COPY services/account/requirements.txt /app/requirements.txt
RUN pip install "/opt/finflow-common[kafka,django]" -r /app/requirements.txt
COPY services/account/ /app/
RUN chmod +x /app/entrypoint.sh && useradd -u 10001 -m app && chown -R app /app
USER app
ENV PORT=8802 DJANGO_SETTINGS_MODULE=account_service.settings SERVICE_NAME=account-service
EXPOSE 8802
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD curl -fsS http://localhost:${PORT}/health/live || exit 1
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["api"]
