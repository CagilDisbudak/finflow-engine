# FinFlow developer commands / Geliştirici komutları
SHELL := /bin/bash
PY := .venv/bin/python
SERVICES := identity account payment orchestrator ledger fraud notification reporting gateway

.PHONY: shard-check vault-up vault-check vault-rotate vault-down sso-check helm-check k8s-kind k8s-kind-test k8s-kind-mesh k8s-kind-mtls k8s-kind-down cdc-up cdc-check cdc-down schemas schemas-check chaos-up chaos-network up-scaled pipeline-bench load-prepare help up down logs ps seed venv test test-% lint fmt frontend-test k8s topics e2e load-100 load-500 load-1000 clean chaos-kafka-stop chaos-kafka-start

help: ## Show targets / Hedefleri göster
	@grep -E '^[a-zA-Z0-9_%-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

up: ## Build and start the whole platform / Tüm platformu derle ve başlat
	docker compose up --build -d
	@echo "Frontend: http://localhost:5173  Gateway: http://localhost:8800/api/v1/docs  Grafana: http://localhost:13000  Jaeger: http://localhost:16686"

down: ## Stop containers / Konteynerleri durdur
	docker compose down

clean: ## Stop and delete volumes / Durdur ve verileri sil
	docker compose down -v

logs: ## Follow logs / Logları izle
	docker compose logs -f --tail=100

ps: ## Container status / Konteyner durumu
	docker compose ps

seed: ## Re-run demo data seeding / Demo verisini yeniden yükle
	docker compose run --rm seed

venv: ## Create the local dev virtualenv / Yerel geliştirme ortamını oluştur
	uv venv -p 3.12 .venv
	uv pip install -p .venv -e "libs/finflow-common[kafka,sqlalchemy,fastapi,django]" -r requirements-dev.txt
	for s in $(SERVICES); do uv pip install -p .venv -r services/$$s/requirements.txt; done

test: ## Run every Python test suite / Tüm Python testlerini çalıştır
	cd libs/finflow-common && ../../$(PY) -m pytest -q
	for s in $(SERVICES); do echo "== $$s =="; (cd services/$$s && ../../$(PY) -m pytest -q) || exit 1; done

test-%: ## Run one service's tests, e.g. make test-ledger
	cd services/$* && ../../$(PY) -m pytest -q --cov

lint: ## Ruff lint / Kod denetimi
	$(PY) -m ruff check libs services scripts loadtest

fmt: ## Ruff format
	$(PY) -m ruff format libs services scripts loadtest

frontend-test: ## Frontend lint + tests + build
	cd frontend && npm run lint && npm run test -- --run && npm run build

HELM_IMAGE ?= alpine/helm:3.16.4
KUBECONFORM = docker run --rm -i ghcr.io/yannh/kubeconform:latest-alpine -strict -summary -kubernetes-version 1.31.0 \
	-schema-location default -schema-location 'https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json'

helm-check: ## Lint the Helm chart and validate every profile (incl. CNPG/Strimzi CRDs) / Helm chart'ını doğrula
	docker run --rm -v "$(CURDIR)/deploy/helm:/charts" -w /charts $(HELM_IMAGE) lint finflow
	for v in values.yaml values-production.yaml values-kind.yaml ci/external-secrets-values.yaml; do \
	  docker run --rm -v "$(CURDIR)/deploy/helm:/charts" -w /charts $(HELM_IMAGE) template finflow finflow -n finflow -f finflow/$$v \
	  > .helm-render.yaml && $(KUBECONFORM) - < .helm-render.yaml && $(PY) scripts/check_k8s_names.py < .helm-render.yaml \
	  || { rm -f .helm-render.yaml; exit 1; }; done; rm -f .helm-render.yaml

VAULT_COMPOSE = docker compose -f docker-compose.yml -f docker-compose.vault.yml
VAULT_ROOT_TOKEN ?= finflow-dev-root
VAULT_OPS = $(VAULT_COMPOSE) run --rm -e VAULT_TOKEN=$(VAULT_ROOT_TOKEN) --entrypoint python vault-init \
	-m finflow_common.vault
VAULT_APPS = identity identity-worker account account-worker payment payment-worker payment-celery orchestrator \
	orchestrator-worker ledger ledger-worker fraud fraud-worker notification notification-worker reporting \
	reporting-worker reporting-celery gateway

vault-up: ## Secrets from Vault instead of compose (ADR-0013) / Gizli bilgiler compose yerine Vault'tan
	$(VAULT_COMPOSE) up -d --build

vault-check: ## Secrets only in Vault, per-service isolation, e2e / Yalnızca Vault'ta, servis bazlı yalıtım
	$(PY) scripts/vault_check.py

vault-rotate: ## New DB passwords + internal token, services recreated / Parolaları yenile, servisleri yeniden oluştur
	$(VAULT_OPS) rotate
	$(VAULT_COMPOSE) up -d --force-recreate --no-deps $(VAULT_APPS)

vault-down: ## Restore the compose passwords and leave the Vault override / Compose parolalarına dön
	$(VAULT_OPS) restore
	docker compose up -d --remove-orphans

sso-check: ## Real single sign-on through the local Dex / Yerel Dex üzerinden gerçek tek oturum açma
	$(PY) scripts/oidc_check.py

k8s-kind: ## Production profile on a local kind cluster (CNPG + Strimzi) / Yerel kind kümesinde üretim profili
	scripts/k8s_kind.sh up

k8s-kind-test: ## End-to-end checks against the kind deployment / kind kurulumuna karşı uçtan uca testler
	scripts/k8s_kind.sh test

k8s-kind-mesh: ## kind + Linkerd: app pods meshed, mTLS between services (ADR-0014) / Linkerd ile mTLS
	MESH=linkerd scripts/k8s_kind.sh up

k8s-kind-mtls: ## Prove gateway → identity calls are mutual TLS / gateway → identity çağrılarının mTLS olduğunu kanıtla
	scripts/k8s_kind.sh mtls

k8s-kind-down: ## Delete the kind cluster / kind kümesini sil
	scripts/k8s_kind.sh down

k8s: ## Regenerate Kubernetes manifests / Kubernetes manifestlerini üret
	python3 scripts/generate_k8s.py

schemas: ## Regenerate the event JSON Schema snapshots / Olay şeması anlık görüntülerini üret
	$(PY) -m finflow_common.events.registry export

schemas-check: ## Snapshots up to date + compatible with HEAD in the running registry / Şemalar güncel ve uyumlu mu
	PY=$(PY) scripts/schema_compat.sh HEAD http://localhost:18081

topics: ## Create Kafka topics against the running stack
	$(PY) -m finflow_common.messaging.topics --bootstrap localhost:19094

e2e: ## End-to-end checks against the running stack / Çalışan sisteme uçtan uca testler
	$(PY) scripts/e2e_check.py

up-scaled: ## Start with more worker replicas (needs ~1 GB more RAM) / Daha fazla worker kopyasıyla başlat
	FRAUD_WORKER_REPLICAS=3 ORCHESTRATOR_WORKER_REPLICAS=3 ACCOUNT_WORKER_REPLICAS=2 PAYMENT_WORKER_REPLICAS=2 docker compose up -d

chaos-up: ## Start the stack behind Toxiproxy / Sistemi Toxiproxy arkasında başlat
	docker compose -f docker-compose.yml -f docker-compose.chaos.yml up -d --build

chaos-network: ## Run the Toxiproxy network-fault scenarios / Ağ hatası senaryolarını çalıştır
	$(PY) scripts/network_chaos.py

shard-check: ## Tenant shards: acme account, inter-entity transfer, reversal, reconciliation / Defter parçaları
	$(PY) scripts/shard_check.py

cdc-up: ## Debezium publishes the outboxes instead of the relays / Outbox'ları relay yerine Debezium yayımlar
	docker compose -f docker-compose.yml -f docker-compose.cdc.yml up -d --build

cdc-check: ## Verify CDC publishing end to end / CDC yayınını uçtan uca doğrula
	$(PY) scripts/cdc_check.py

cdc-down: ## Back to the relays: remove connectors, drop slots / Relay'lere dön: bağlayıcıları ve slotları kaldır
	docker compose -f docker-compose.yml -f docker-compose.cdc.yml run --rm --entrypoint python cdc-init \
	  -m finflow_common.outbox.cdc remove --connect http://connect:8083
	docker compose up -d --remove-orphans

pipeline-bench: ## Measure settlement throughput (3,000 transfers) / Ödeme hattı hızını ölç
	$(PY) loadtest/pipeline_bench.py --transfers 3000 --label manual

load-prepare: ## Disable rate limits for load tests / Yük testi için sınırları kapat
	RATE_LIMIT_ENABLED=false IDENTITY_THROTTLE_ENABLED=false OTEL_SAMPLE_RATIO=0.05 docker compose up -d

load-100: ## Locust 100 users, 3 min (headless) / 100 kullanıcı
	$(PY) -m locust -f loadtest/locustfile.py --headless -u 100 -r 20 -t 3m --host http://localhost:8800 --csv loadtest/results/raw/u100 --html loadtest/results/u100.html

load-500: ## Locust 500 users / 500 kullanıcı
	$(PY) -m locust -f loadtest/locustfile.py --headless -u 500 -r 50 -t 3m --host http://localhost:8800 --csv loadtest/results/raw/u500 --html loadtest/results/u500.html

load-1000: ## Locust 1000 users / 1000 kullanıcı
	$(PY) -m locust -f loadtest/locustfile.py --headless -u 1000 -r 100 -t 3m --host http://localhost:8800 --csv loadtest/results/raw/u1000 --html loadtest/results/u1000.html

chaos-kafka-stop: ## Real broker interruption (outboxes buffer) / Gerçek broker kesintisi
	docker compose stop kafka

chaos-kafka-start: ## Restore the broker / Broker'ı geri getir
	docker compose start kafka
