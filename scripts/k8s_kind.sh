#!/usr/bin/env bash
# Deploy FinFlow's production profile (CloudNativePG + Strimzi, shrunk to one instance each) to a local kind cluster.
# FinFlow üretim profilini (CloudNativePG + Strimzi, tek örneğe küçültülmüş) yerel bir kind kümesine kurar.
#
#   scripts/k8s_kind.sh up      create cluster, load images, install operators + chart (needs ~7 GB Docker memory)
#   scripts/k8s_kind.sh test    port-forward the gateway and run the end-to-end checks
#   scripts/k8s_kind.sh mtls    prove that service-to-service calls are mutual TLS (needs MESH=linkerd at "up")
#   scripts/k8s_kind.sh down    delete the cluster
#
#   MESH=linkerd scripts/k8s_kind.sh up   also installs Linkerd and meshes the app pods (ADR-0014)
#
# Images: build them first with `docker compose build` (tags finflow/<service>:local). helm runs in a container on
# the kind network, so no local helm install is needed. / helm kind ağındaki bir kapsayıcıda çalışır.
set -euo pipefail
CLUSTER="${KIND_CLUSTER:-finflow}"
NS="${NAMESPACE:-finflow}"
CNPG_VERSION="${CNPG_VERSION:-1.30.2}"
STRIMZI_VERSION="${STRIMZI_VERSION:-1.3.1}"
HELM_IMAGE="${HELM_IMAGE:-alpine/helm:3.16.4}"
MESH="${MESH:-}"
LINKERD_VERSION="${LINKERD_VERSION:-2026.12.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGES="identity account payment orchestrator ledger fraud notification reporting gateway frontend"
# Data-plane images the operators would otherwise pull 8× in parallel inside the node (one pull failed in testing).
# Operatörlerin düğüm içinde paralel çekeceği veri katmanı imajları (denemede bir çekme başarısız oldu).
PRELOAD="${PRELOAD:-ghcr.io/cloudnative-pg/postgresql:16.6 quay.io/strimzi/kafka:${STRIMZI_VERSION}-kafka-4.3.2 redis:7-alpine ghcr.io/aiven-open/karapace:6.2.4}"
PLATFORM="linux/$(docker version --format '{{.Server.Arch}}')"
CTX="kind-$CLUSTER"
k() { kubectl --context "$CTX" "$@"; }

up() {
  kind get clusters | grep -qx "$CLUSTER" || kind create cluster --name "$CLUSTER" --wait 120s
  for img in $IMAGES; do
    echo "loading finflow/$img:local"
    kind load docker-image "finflow/$img:local" --name "$CLUSTER" >/dev/null
  done
  # Multi-arch images: `kind load docker-image` fails with Docker Desktop's containerd store → single-arch archive.
  # Çok mimarili imajlar: tek mimarili arşiv olarak yüklenir.
  archive="$(mktemp)"
  for img in $PRELOAD; do
    echo "preloading $img"
    docker pull -q --platform "$PLATFORM" "$img" >/dev/null
    docker save --platform "$PLATFORM" -o "$archive" "$img" && kind load image-archive "$archive" --name "$CLUSTER"
  done
  rm -f "$archive"
  k apply --server-side -f "https://github.com/cloudnative-pg/cloudnative-pg/releases/download/v${CNPG_VERSION}/cnpg-${CNPG_VERSION}.yaml"
  k create namespace "$NS" --dry-run=client -o yaml | k apply -f -
  # The release manifest binds the operator to namespace "myproject" – rewrite it. / Namespace yeniden yazılır.
  curl -fsSL "https://github.com/strimzi/strimzi-kafka-operator/releases/download/${STRIMZI_VERSION}/strimzi-cluster-operator-${STRIMZI_VERSION}.yaml" \
    | sed "s/namespace: myproject/namespace: ${NS}/" | k apply -n "$NS" --server-side -f -
  k -n cnpg-system rollout status deploy/cnpg-controller-manager --timeout=300s
  k -n "$NS" rollout status deploy/strimzi-cluster-operator --timeout=300s
  kubeconfig="$(mktemp)"
  certs="$(mktemp -d)"
  trap 'rm -f "$kubeconfig"; rm -rf "$certs"' EXIT
  kind get kubeconfig --name "$CLUSTER" --internal > "$kubeconfig"
  helm() { docker run --rm --network kind -v "$kubeconfig:/root/.kube/config:ro" -v "$ROOT/deploy/helm:/charts:ro" \
             -v "$certs:/certs:ro" "$HELM_IMAGE" "$@"; }
  mesh_flag=""
  if [ "$MESH" = linkerd ]; then
    "$ROOT/.venv/bin/python" "$ROOT/scripts/linkerd_certs.py" "$certs"
    helm upgrade --install linkerd-crds linkerd-crds --repo https://helm.linkerd.io/edge --version "$LINKERD_VERSION" \
      -n linkerd --create-namespace --wait
    helm upgrade --install linkerd-control-plane linkerd-control-plane --repo https://helm.linkerd.io/edge \
      --version "$LINKERD_VERSION" -n linkerd --wait --timeout 10m \
      --set-file identityTrustAnchorsPEM=/certs/ca.crt \
      --set-file identity.issuer.tls.crtPEM=/certs/issuer.crt --set-file identity.issuer.tls.keyPEM=/certs/issuer.key
    mesh_flag="--set mesh.linkerd=true"
  fi
  # Retried once: on a busy laptop the CNPG webhook may be briefly unreachable while its controller restarts.
  # Bir kez yeniden denenir: yoğun makinede CNPG webhook'u denetleyici yeniden başlarken kısa süre erişilemeyebilir.
  for attempt in 1 2; do
    # shellcheck disable=SC2086
    if helm upgrade --install finflow /charts/finflow -n "$NS" -f /charts/finflow/values-kind.yaml $mesh_flag \
        --wait --wait-for-jobs --timeout 30m; then
      break
    fi
    [ "$attempt" = 2 ] && exit 1
    echo "helm failed – waiting for the operators and retrying"
    k -n cnpg-system rollout status deploy/cnpg-controller-manager --timeout=300s
    sleep 20
  done
  k -n "$NS" get pods
}

test_stack() {
  k -n "$NS" port-forward svc/gateway 18800:8800 >/dev/null 2>&1 &
  pf=$!
  trap 'kill $pf 2>/dev/null || true' EXIT
  sleep 3
  GATEWAY_URL=http://localhost:18800 \
  DEMO_USER_PASSWORD="$(k -n "$NS" get secret finflow-secrets -o jsonpath='{.data.demo-user-password}' | base64 -d)" \
    "$ROOT/.venv/bin/python" "$ROOT/scripts/e2e_check.py"
}

mtls() {
  # Linkerd proxies count every request with its TLS status and the peer's workload identity.
  # Linkerd vekilleri her isteği TLS durumu ve karşı tarafın iş yükü kimliğiyle sayar.
  pod="$(k -n "$NS" get pod -l app.kubernetes.io/name=identity -o jsonpath='{.items[0].metadata.name}')"
  echo "containers in $pod: $(k -n "$NS" get pod "$pod" -o jsonpath='{.spec.containers[*].name} {.spec.initContainers[*].name}')"
  k -n "$NS" port-forward "pod/$pod" 14191:4191 >/dev/null 2>&1 &
  pf=$!
  trap 'kill $pf 2>/dev/null || true' EXIT
  sleep 3
  metrics="$(curl -fsS http://localhost:14191/metrics)"
  echo "$metrics" | grep -E '^request_total\{direction="inbound"' | grep -o 'tls="[a-z_]*"\|client_id="[^"]*"' | sort | uniq -c
  if echo "$metrics" | grep -E '^request_total\{direction="inbound"' | grep -q 'client_id="gateway.'"$NS"'.serviceaccount'; then
    echo "OK: gateway → identity requests arrive over mutual TLS with the gateway's workload identity"
  else
    echo "FAIL: no mTLS requests from the gateway identity" >&2
    exit 1
  fi
}

case "${1:-up}" in
  up) up ;;
  test) test_stack ;;
  mtls) mtls ;;
  down) kind delete cluster --name "$CLUSTER" ;;
  *) echo "usage: $0 up|test|down" >&2; exit 64 ;;
esac
