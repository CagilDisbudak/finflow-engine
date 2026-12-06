# ADR-0011: Helm chart with a CloudNativePG + Strimzi production profile / CloudNativePG + Strimzi üretim profilli Helm chart

* Status: Accepted · Date: 2026-12-06

## Context
Compose and the generated Kustomize base both run **one PostgreSQL server** for all eight service databases and
**one Kafka broker**. The capacity work (docs/benchmarks.md) showed that once worker replicas scale out, PostgreSQL
is the next shared bottleneck. A single server also means:

* one connection limit, one WAL and one failure domain for every service;
* backups, upgrades and failovers can only happen for all services at once.

A single broker has no replication: the transaction state log and the event topics have RF 1.

## Decision
A Helm chart (`deploy/helm/finflow`) with two profiles. The same templates render both.

* **`bundled`** (default) mirrors compose: one PostgreSQL StatefulSet with one database and role per service, and one
  KRaft broker.
* **`operators`** (`values-production.yaml`) is the production profile:
  * **One CloudNativePG `Cluster` per service.** Each has 3 instances, pod anti-affinity, optional Barman object-store
    backups with a `ScheduledBackup`, and an optional PodMonitor. The database is `finflow_<svc>`, owned by
    `<svc>_svc`. CNPG generates the credentials, and the pods build `DATABASE_URL` from the `finflow-<svc>-db-app`
    secret. Every service therefore has its own server, connection budget, WAL, failover, backups and upgrade
    window.
  * **Strimzi** runs a KRaft `KafkaNodePool` (3 combined nodes) with RF 3 and min ISR 2. This also covers the
    transaction state log (ADR-0009). Every catalog topic becomes a `KafkaTopic` generated from
    `files/topics.json`; a unit test keeps that file in sync with the catalog.
  * The profile also enables an ingress with TLS, HPAs for the edge and money-path APIs, PDBs, and 2 replicas for
    APIs and workers.

**Shared by both profiles:**
* Secrets are generated once and kept across upgrades (`lookup`, `resource-policy: keep`), or supplied through
  `existingSecret`.
* Network policies: default deny, same namespace only, and the operators can reach their instances.
* Jobs are named per release revision because Jobs are immutable: topic creation (bundled profile), schema
  registration (the deploy gate) and the demo staff accounts.

**Two image changes found while validating on Kubernetes:**
* The frontend's nginx used Docker's embedded DNS server (`127.0.0.11`) and the short name `gateway`. nginx's
  resolver ignores DNS search domains, so neither works in Kubernetes. An entrypoint now reads the resolver from
  `/etc/resolv.conf` and the upstream from `GATEWAY_UPSTREAM`; the chart passes the fully qualified name. Compose
  is unchanged.
* nginx runs as a non-numeric user, so the chart sets `runAsUser: 101` (the kubelet must be able to verify
  non-root) and the `net.ipv4.ip_unprivileged_port_start=0` sysctl for port 80.

**Found only on a real cluster.** Ten catalog topics contain `_` (`payment.status_changed`, …). The `KafkaTopic`
resource name must follow RFC 1123, but kubeconform validates only the schema and passed them. The first kind
install failed on them. Each resource is now named with `-` instead of `_`, and the real name goes in
`spec.topicName`. `scripts/check_k8s_names.py` (part of `make helm-check`) now rejects names the API server would
refuse.

**Found only on a real cluster (2).** Strimzi creates `KafkaTopic` resources asynchronously. Four workers started
before their topics existed. They logged "Subscribed topic not available" once and then never joined their consumer
group: no error, no assignment, until they were restarted. Compose never showed this because `kafka-init` runs
first. The consumer runtime now subscribes only once every topic exists. It logs `consumer_waiting_for_topics`, and
after 10 minutes it gives up and lets the worker loop restart. This is covered by a unit test and by a real-broker
test that starts the consumer before its topic exists.

**Versions.** Strimzi 1.3 serves only `kafka.strimzi.io/v1` and Kafka 4.2–4.3, so the operators profile runs
Kafka 4.3, while compose and the bundled profile run 3.9. The clients (librdkafka 2.x, Karapace) work with both.

**Validation.**
* `make helm-check` (CI job `helm`) lints the chart and validates all three profiles with kubeconform. It checks
  them against the Kubernetes schemas and the CNPG and Strimzi CRD schemas, with nothing skipped.
* `make k8s-kind` installs CNPG 1.30 and Strimzi 1.3 on kind, loads the local images and installs the shrunk
  operators profile (`values-kind.yaml`). `make k8s-kind-test` then runs the end-to-end checks through a
  port-forward.
  **Result:** 33 pods, 8 healthy CNPG clusters, a ready Strimzi Kafka 4.3 with 51 `KafkaTopic`s, all jobs
  complete, and **e2e 39/39**. The values for kind enable the failure-lab flags, because the e2e checks pin
  fraud decisions with them. Two operational lessons from the single laptop node:
  * the operators' data-plane images are preloaded (eight parallel in-node pulls of the same image failed once);
  * the Helm step is retried once (the CNPG webhook was unreachable while its controller restarted under load).

## Consequences
* ✅ Per-service failure, scaling and maintenance domains for the data layer, plus replicated Kafka. This is the
  setting in which transactions and min-ISR guarantees mean something.
* ✅ One chart covers laptop, kind and production; the Kustomize base stays as a minimal reference.
* ⚠️ The production profile needs two operators and more resources: 8 × 3 PostgreSQL instances plus 3 Kafka nodes.
* ⚠️ Separate databases rule out cross-service SQL. FinFlow never relied on it: services talk over Kafka and
  internal APIs only.

## Türkçe özet
**Profiller.** Helm chart'ının iki profili vardır:
* `bundled`: compose'un aynısı; tek PostgreSQL ve tek Kafka.
* `operators` (üretim):
  * Her servis için 3 örnekli ayrı bir CloudNativePG kümesi; bağlantı sınırı, WAL, yük devretme ve yedekleme
    servis başına ayrılır.
  * Strimzi ile replikasyonlu KRaft Kafka (RF 3, min ISR 2). Topic'ler katalogdan üretilen `KafkaTopic`
    kaynaklarıdır.

**Kubernetes'te bulunan iki imaj sorunu düzeltildi:**
* Ön yüz nginx'i artık çözümleyiciyi `/etc/resolv.conf`'tan, gateway adresini `GATEWAY_UPSTREAM`'den okuyor.
* Chart, kimliği doğrulanabilir yetkisiz bir kullanıcı (`runAsUser: 101`) ve port 80 için gereken sysctl'i ayarlıyor.

**Doğrulama.**
* `make helm-check`: chart'ı ve her profili şemalara göre doğrular (CI'da).
* `make k8s-kind`: kind üzerinde operatörlerle gerçek kurulum yapar.

**Gerçek kümede bulunan hata.** Gerçek küme, kubeconform'un geçirdiği bir hatayı yakaladı: alt çizgi içeren topic
adları geçersiz kaynak adlarıdır. Artık kaynak adında `-` kullanılır, gerçek ad `spec.topicName`'dedir; ad kontrolü
de `make helm-check`'e eklendi.

İkinci bulgu: topic'leri henüz yokken abone olan worker'lar gruba hiç katılmadı. Tüketici artık tüm topic'ler
oluşana kadar abone olmayı bekliyor.
