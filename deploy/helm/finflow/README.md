# FinFlow Helm chart / FinFlow Helm chart'ı

Educational simulation – no real money. / Yalnızca eğitim amaçlı simülasyon – gerçek para yok.

## Profiles / Profiller
| Profile | Databases | Kafka | Use |
|---|---|---|---|
| `bundled` (`values.yaml`) | one PostgreSQL StatefulSet, one database + role per service | one KRaft broker (StatefulSet) | development, demos |
| `operators` (`values-production.yaml`) | **one CloudNativePG cluster per service** (3 instances, anti-affinity, optional Barman backups) | Strimzi (KRaft node pool, RF 3 / min ISR 2), `KafkaTopic` per catalog topic | production |
| `operators`, shrunk (`values-kind.yaml`) | one instance per cluster | one node | local smoke test on kind |

Both profiles ship Redis, Karapace (schema registry), every service (API + worker + Celery where needed), the
frontend, network policies and one-off jobs: topic creation (bundled profile), schema registration (deploy gate,
ADR-0009) and the demo staff accounts. The production profile also turns on the ingress (TLS), HPAs and PDBs.

## Install / Kurulum
```bash
# development / geliştirme
helm upgrade --install finflow deploy/helm/finflow -n finflow --create-namespace

# production – operators first / üretim – önce operatörler
kubectl apply --server-side -f https://github.com/cloudnative-pg/cloudnative-pg/releases/download/v1.30.2/cnpg-1.30.2.yaml
kubectl create namespace finflow
curl -fsSL https://github.com/strimzi/strimzi-kafka-operator/releases/download/1.3.1/strimzi-cluster-operator-1.3.1.yaml \
  | sed 's/namespace: myproject/namespace: finflow/' | kubectl apply -n finflow --server-side -f -
helm upgrade --install finflow deploy/helm/finflow -n finflow -f deploy/helm/finflow/values-production.yaml
```
Local end to end on kind: `make k8s-kind` → `make k8s-kind-test` → `make k8s-kind-down`.
Static checks (CI): `make helm-check` lints the chart and validates every profile against the Kubernetes and the
CNPG/Strimzi CRD schemas.

## Notes / Notlar
* **One release per namespace.** Service names (`gateway`, `identity`, …) are fixed because the services address
  each other by name.
* **Secrets.** The internal token, the JWT key, the Django keys and the bundled database passwords are generated
  once in `finflow-secrets`. The secret is kept on upgrades (`lookup`) and on uninstall
  (`helm.sh/resource-policy: keep`). If you manage it yourself (Vault, External Secrets), set
  `secrets.existingSecret`.
* **Database URLs.** In the operators profile, CloudNativePG creates `finflow-<service>-db-app`. The pods read the
  owner's username and password from it and build `DATABASE_URL` from them. FastAPI services use
  `postgresql+psycopg://`, Django services use `postgresql://`.
* **Migrations.** Each API pod runs its migrations when it starts. They are idempotent: if two pods run them at the
  same time, the second fails, restarts, and then finds nothing left to do.
* **Topics.** `files/topics.json` is generated from the event catalog with
  `python -m finflow_common.messaging.topics --json`. A unit test keeps it in sync with the catalog.
* **Kafka versions.** Strimzi 1.x serves only `kafka.strimzi.io/v1` and Kafka 4.2–4.3, so the operators profile
  runs Kafka 4.3. The bundled profile and compose run 3.9.

## Türkçe özet
**Profiller:**
* `bundled`: geliştirme için tek PostgreSQL ve tek Kafka.
* `operators`: üretim profili. Servis başına ayrı bir CloudNativePG kümesi (3 örnek) ve Strimzi Kafka
  (RF 3, min ISR 2).
* `values-kind.yaml`: üretim profilinin tek örneğe küçültülmüş hâli; kind üzerinde yerel deneme içindir
  (`make k8s-kind`).

**Gizli anahtarlar:** Bir kez üretilir; yükseltmede ve kaldırmada korunur. Kendiniz yönetecekseniz
`secrets.existingSecret` değerini verin.

**Diğer:**
* Migrasyonlar API pod'larının açılışında çalışır.
* Topic listesi olay kataloğundan üretilir.
* `make helm-check` chart'ı denetler ve her profili şemalara göre doğrular.
