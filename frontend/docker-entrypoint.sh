#!/bin/sh
# Writes the runtime nginx settings, then starts nginx. / Çalışma anı nginx ayarlarını yazar, nginx'i başlatır.
#   NGINX_RESOLVER    default: first nameserver in /etc/resolv.conf (Docker 127.0.0.11, Kubernetes kube-dns)
#   GATEWAY_UPSTREAM  default: http://gateway:8800 (Kubernetes: http://gateway.<namespace>.svc.cluster.local:8800)
set -eu
resolver="${NGINX_RESOLVER:-$(awk '/^nameserver/ { print $2; exit }' /etc/resolv.conf)}"
cat > /tmp/nginx-runtime.conf <<CONF
resolver ${resolver:-127.0.0.11} valid=30s ipv6=off;
map \$host \$gateway { default ${GATEWAY_UPSTREAM:-http://gateway:8800}; }
CONF
exec nginx -g "daemon off;"
