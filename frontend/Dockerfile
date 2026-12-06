# syntax=docker/dockerfile:1.7
# FinFlow frontend – multi-stage build / çok aşamalı derleme
#   1) node: install deps + `npm run build` (tsc -b && vite build)
#   2) nginx:alpine: serve dist/ as an unprivileged user, proxy /api and /.well-known to the gateway

# ---------------------------------------------------------------- build stage
FROM node:26-alpine AS build
WORKDIR /app
ENV CI=true
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Base path of the API as seen by the browser (nginx proxies it to the gateway).
ARG VITE_API_BASE_URL=/api/v1
ENV VITE_API_BASE_URL=${VITE_API_BASE_URL}
# Pre-filled demo login (synthetic seed accounts only); set VITE_DEMO_LOGIN=false to disable.
# Demo girişi formu doldurur (yalnızca sentetik hesaplar); kapatmak için VITE_DEMO_LOGIN=false.
ARG VITE_DEMO_LOGIN=true
ARG VITE_DEMO_PASSWORD=Demo!Pass2026
ENV VITE_DEMO_LOGIN=${VITE_DEMO_LOGIN} VITE_DEMO_PASSWORD=${VITE_DEMO_PASSWORD}
RUN npm run build

# ---------------------------------------------------------------- runtime stage
FROM nginx:1.29-alpine AS runtime
LABEL org.opencontainers.image.title="finflow-frontend" \
      org.opencontainers.image.description="FinFlow dashboard – educational simulation, no real money"

# Full nginx config (pid/temp paths in /tmp so the worker can run as the non-root "nginx" user).
COPY nginx.conf /etc/nginx/nginx.conf
COPY --chmod=0755 docker-entrypoint.sh /usr/local/bin/finflow-entrypoint.sh
COPY --from=build /app/dist /usr/share/nginx/html

RUN rm -f /etc/nginx/conf.d/default.conf \
 && printf 'resolver 127.0.0.11 valid=30s ipv6=off;\nmap $host $gateway { default http://gateway:8800; }\n' > /tmp/nginx-runtime.conf && chown nginx:nginx /tmp/nginx-runtime.conf \
 && chown -R nginx:nginx /usr/share/nginx/html /var/cache/nginx \
 && nginx -t -c /etc/nginx/nginx.conf \
 && rm -rf /tmp/*_temp /tmp/nginx.pid

# Non-root: Docker (>= 20.10) sets net.ipv4.ip_unprivileged_port_start=0 inside containers,
# so the unprivileged user can still listen on port 80 (compose maps 5173:80).
# Root olmayan kullanıcı: Docker kapsayıcı içinde 80 numaralı porta bağlanmaya izin verir.
USER nginx
EXPOSE 80

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q -O /dev/null http://127.0.0.1/healthz || exit 1

CMD ["/usr/local/bin/finflow-entrypoint.sh"]
