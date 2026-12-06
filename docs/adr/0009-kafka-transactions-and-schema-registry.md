# ADR-0009: Kafka transactions and a schema registry / Kafka transaction'ları ve şema kaydı

* Status: Accepted · Date: 2026-12-06

## Context
Two gaps remained after ADR-0003:

1. **Partial batches.** The relay published a batch with an idempotent producer and marked the acknowledged rows.
   If the broker failed halfway, consumers had already seen the first part of the batch. The consumer runtime also
   moved a failed message to its retry/DLQ topic and *then* committed the offset: a crash between the two steps
   forwarded the message a second time.
2. **Contracts lived only in code.** Event payloads are pydantic models in `finflow-common`. Nothing outside the
   code recorded which versions exist, and nothing stopped a change that older messages no longer satisfy (a new
   required field, a removed enum value) from being deployed.

## Decision
**Kafka transactions.** Every worker producer is transactional (`KAFKA_TRANSACTIONS=true` by default):

* The outbox relay publishes each batch in one transaction, and consumers read with
  `isolation.level=read_committed`, so they see a whole batch or none of it. If one message fails (for example it is
  too large), the transaction is aborted. That row counts an attempt and backs off. The other rows are marked
  `TransactionAborted` and are retried in the next round without counting an attempt. Later rows with the failing
  row's key wait (hold-back), so per-key order is kept.
* **Read-process-write:** in single-message mode, the consumer forwards a failed message to its retry/DLQ topic
  *and* commits the consumed offset in one transaction (`send_offsets_to_transaction` with the group metadata).
  Before that transaction it commits the earlier offsets synchronously, so an async commit that arrives late
  cannot move the group's offset backwards. Batch mode (the reporting projection) does not do this: a batch's
  offsets may only be committed after its database transaction.
* `transactional.id = <client id>-<hostname>`. This id stays the same when a worker restarts, so the restarted
  worker fences its predecessor and aborts any transaction the predecessor left open. A transaction that is never
  aborted this way times out after 30 s (`transaction.timeout.ms`).

**Schema registry.** Karapace 6.2 provides the Confluent Schema Registry API. It runs in compose and stores its
data in the `_schemas` topic.

* Each catalog entry produces one JSON Schema: the envelope with its typed payload, references inlined, draft-07.
  The subject is `finflow.<event_type>.v<schema_version>`.
* Compatibility is `BACKWARD_TRANSITIVE`. A breaking change needs a new `schema_version`, which means a new
  subject.
* Registered payloads use a **closed** content model (`additionalProperties: false`). Producers serialise from the
  model, so they never send fields outside it. With a closed model the registry accepts an added optional field
  and rejects a removed or newly required field. Forward compatibility comes from the consumers: payload models
  ignore unknown fields (`extra="ignore"`).
* Karapace 6.2 accepts a removed enum value; we checked this against the running registry. Our tooling therefore
  adds a rule on top: enum values may be added but never removed.
* **Three gates:**
  1. A unit test fails when `contracts/schemas/*.json` differs from the code (`make schemas` regenerates the
     files), so every contract change appears in the review diff.
  2. The CI job `schema-compat` registers the target branch's snapshots in a fresh registry, then checks the
     branch's snapshots against them.
  3. The compose job `schema-init` registers the schemas of the code being started. Workers start only after it
     succeeds.
* The relay adds the headers `schema_subject` and `schema_id` to each message. A registry outage never blocks
  money movement: the headers are left out, a warning is logged, and lookups are negatively cached for 60 s.

## Why JSON Schema and not Avro / Protobuf
The roadmap entry said "Avro / Protobuf". We kept JSON on the wire and registered JSON Schemas:

* The pydantic models remain the single source of truth.
* The Event Explorer, DLQ tooling, `kcat` and logs stay human-readable.
* The registry still provides what Avro/Protobuf would add here: versioned contracts, compatibility checks and
  schema ids on messages.

Switching the encoding later is a producer/consumer serializer change behind the same subjects.

## Consequences
* ✅ Outbox batches and retry/DLQ moves are atomic: no partial batches, and no message is forwarded twice.
* ✅ Incompatible contract changes fail in CI, before deployment, and again at deploy time.
* ⚠️ Transactions add one round trip per batch for the commit (≈ ms) and a transaction coordinator to the
  broker's work. `KAFKA_TRANSACTIONS=false` turns them off.
* ⚠️ Offsets are no longer contiguous: every transaction writes a commit marker that takes an offset but is never
  delivered. If consumers committed `offset + 1` of the last message, each partition would show a lag of 1
  forever. Consumers therefore enable `enable.partition.eof` and commit the end offset when they reach the end of
  a partition. Lag returns to 0 at rest (tested against the broker).
  This commit is skipped for a partition that is paused, or that was rewound after a failure, until its message
  has been processed again. Otherwise the commit could move past that unprocessed message.
* ⚠️ Consumers are still at-least-once across the database boundary. A crash between the database commit and the
  offset commit causes a redelivery, so the inbox (ADR-0003) remains necessary.
* ⚠️ One more container (~220 MB).
* ⚠️ Karapace 6.2 did not recover by itself after a broker stall: its schema reader left the group and stayed
  unready. In compose a small watchdog (`infra/schema-registry/watchdog.py`) ends the process after 90 s without
  readiness, and the restart policy starts it again; in Kubernetes a liveness probe does the same.
  The compose deploy gate has a cost: if the registry is unhealthy when `docker compose up` runs, the workers do
  not start until it is healthy. Kubernetes workers do not wait for the `schema-init` Job.

## Türkçe özet
**Kafka transaction'ları:**
* Worker üreticileri transaction kullanır.
* Relay her partiyi tek transaction'da yayımlar. Tüketiciler `read_committed` okuduğu için partinin ya hepsini ya
  hiçbirini görür.
* Partideki bir mesaj başarısız olursa transaction iptal edilir. Yalnızca o satır deneme sayar ve geri çekilir;
  diğer satırlar bir sonraki turda deneme saymadan yayımlanır. Anahtar bazlı sıra korunur.
* Tekli modda tüketici, başarısız mesajı retry/DLQ topic'ine iletmeyi ve okunan ofseti aynı transaction'da commit
  eder (read-process-write). Böylece çökme mesajı ne kaybettirir ne de iki kez iletir.

**Şema kaydı:**
* Compose'da Karapace çalışır. Her olay tipinin pydantic modelinden üretilen bir JSON Schema'sı vardır.
* Subject `finflow.<olay>.v<sürüm>`, uyumluluk seviyesi `BACKWARD_TRANSITIVE`. Kayıtlı içerik modeli kapalıdır;
  ileri uyumluluğu, bilinmeyen alanları yok sayan tüketiciler sağlar.
* Karapace silinen enum değerlerini yakalamadığı için bu kural ayrıca kontrol edilir.
* Üç kapı vardır:
  1. Kodla `contracts/schemas` dosyaları farklıysa birim testi başarısız olur.
  2. CI hedef dalın şemalarına karşı uyumluluğu kontrol eder.
  3. Compose'daki `schema-init` adımı başarılı olmadan worker'lar başlamaz.
* Kayıt erişilemezse para hareketi durmaz; yalnızca şema başlıkları eklenmez.
* Transaction işaretçileri ofset harcar. Bu yüzden tüketiciler bölüm sonuna ulaştığında bitiş ofsetini commit
  eder; böylece beklemedeki gecikme 0 olur.
* Karapace broker takılmasından sonra kendiliğinden toparlanmadı. Compose'da bir watchdog, Kubernetes'te
  liveness probe onu yeniden başlatır.
* Avro/Protobuf yerine JSON Schema seçildi: mesajlar okunabilir kalır, pydantic modelleri tek kaynak olarak
  kalır ve uyumluluk güvencesi aynıdır.
