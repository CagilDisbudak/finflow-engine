# FinFlow Identity Service – build context = repository root.
# FinFlow Kimlik Servisi – derleme bağlamı = depo kökü.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY libs/finflow-common /opt/finflow-common
COPY services/identity/requirements.txt /app/requirements.txt
RUN pip install "/opt/finflow-common[kafka,django]" -r /app/requirements.txt
COPY services/identity/ /app/
# /keys holds the RS256 signing key (mount a volume; dev auto-generation writes it with mode 600).
# /keys RS256 imzalama anahtarını tutar (birim bağlayın; geliştirmede 600 izniyle üretilir).
RUN chmod +x /app/entrypoint.sh && useradd -u 10001 -m app && mkdir -p /keys && chmod 700 /keys \
    && chown -R app /app /keys
USER app
ENV PORT=8801 \
    SERVICE_NAME=identity-service \
    DJANGO_SETTINGS_MODULE=identity_service.settings \
    JWT_PRIVATE_KEY_PATH=/keys/jwt_private.pem
EXPOSE 8801
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD curl -fsS http://localhost:${PORT}/health/live || exit 1
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["api"]
