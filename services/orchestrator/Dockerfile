# FinFlow Transaction Orchestrator – build context = repository root.
# FinFlow İşlem Orkestratörü – derleme bağlamı = depo kökü.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY libs/finflow-common /opt/finflow-common
COPY services/orchestrator/requirements.txt /app/requirements.txt
RUN pip install "/opt/finflow-common[kafka,sqlalchemy,fastapi]" -r /app/requirements.txt
COPY services/orchestrator/ /app/
RUN rm -rf /app/tests /app/.hypothesis /app/.pytest_cache \
    && chmod +x /app/entrypoint.sh && useradd -u 10001 -m app && chown -R app /app
USER app
ENV PORT=8804 SERVICE_NAME=orchestrator-service
EXPOSE 8804
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD curl -fsS http://localhost:${PORT}/health/live || exit 1
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["api"]
