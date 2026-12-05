# ADR-0001: Apache Kafka as the event backbone / Olay omurgası olarak Apache Kafka

* Status: Accepted · Date: 2026-12-05

## Context
Services must communicate without sharing databases, survive the temporary loss of any participant,
replay history for projections (reporting, fraud features, event explorer) and keep per-payment ordering.

## Decision
Use Apache Kafka (KRaft, no ZooKeeper) for **all** inter-service communication: saga commands
(`account.commands`, `ledger.commands`, `fraud.commands`, `payment.commands`) and domain events (one topic per
event type). Every payment-related message is keyed by `payment_id`. Producers use `acks=all` and
idempotence; consumers commit offsets manually after their DB transaction. Retry topics
(`retry.<group>`) with exponential backoff and DLQs (`dlq.<group>`) per consumer group.

## Consequences
* ✅ Durable, replayable log; consumers can be offline and catch up; new projections can be built from history.
* ✅ Per-key ordering is exactly what a payment saga needs; partitions scale consumers horizontally.
* ✅ Consumer groups give independent fan-out (orchestrator, reporting and fraud read the same events).
* ⚠️ At-least-once delivery → every consumer must be idempotent (see ADR-0004/0003).
* ⚠️ No ordering across keys/topics; handlers tolerate it (state machine raises retryable errors on out-of-order commands).
* ⚠️ Operational weight (brokers, monitoring lag). Single broker locally; RF=3 recommended in production.

## Alternatives considered
* **RabbitMQ**: great for task queues, but no replayable log and weaker partition-ordered semantics.
* **Synchronous REST between services**: temporal coupling; a ledger outage would fail payments instead of delaying them.
* **PostgreSQL LISTEN/NOTIFY or a shared DB queue**: violates data ownership and does not scale out.

## Türkçe özet
Servisler arası tüm iletişim (saga komutları ve alan olayları) Kafka üzerinden yapılır. Ödeme mesajları
`payment_id` ile anahtarlanarak ödeme başına sıralama sağlanır. Kafka kalıcı ve yeniden oynatılabilir bir
günlük sunar; tüketiciler çevrimdışı kalıp sonra yetişebilir. Bedeli: en az bir kez teslim nedeniyle tüm
tüketiciler idempotent olmalıdır ve anahtarlar/topic'ler arasında sıralama garantisi yoktur.
