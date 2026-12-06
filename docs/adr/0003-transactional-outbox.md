# ADR-0003: Transactional outbox / Transactional outbox deseni

* Status: Accepted · Date: 2026-12-05

## Context
"Write to the database, then publish to Kafka" has two failure windows: the process can crash after the
commit (event lost → saga never continues) or the publish can succeed and the commit fail (event describes
something that never happened). Distributed transactions (XA/2PC) across PostgreSQL and Kafka are not an option.

## Decision
Every service writes its events into an `outbox_messages` table **in the same transaction** as the
business change. A relay (one per service worker) selects pending rows with
`FOR UPDATE SKIP LOCKED` in id order – guarded by a per-service transaction-scoped advisory lock, so with
several worker replicas only one relay publishes at a time and per-key order is kept – publishes them with an idempotent `acks=all` producer and marks them
`PUBLISHED` only after broker acknowledgement; failures get exponential backoff and become `FAILED` after
N attempts (visible to reconciliation and dashboards). Consumers record processed event ids in
`processed_events` (inbox) inside their own business transaction.

Since ADR-0009 each relay batch is one Kafka transaction (all-or-nothing for `read_committed` consumers).
ADR-0009'dan beri her relay partisi tek bir Kafka transaction'ıdır.

## Why at-least-once is not exactly-once
The relay can crash after Kafka acknowledged a message but before the row is marked published → the message is
published again. A consumer can crash after committing its DB transaction but before committing the Kafka
offset → the message is delivered again. Retries re-deliver by design. Therefore **exactly-once business
effects come only from idempotent consumers**: the inbox de-duplicates identical events and natural keys
(`reference`, `operation_id`, `payment_id`) de-duplicate re-sent commands that carry new event ids.

## Consequences
* ✅ No lost or phantom events; recovery after any crash is "just run the relay again".
* ✅ Broker outages degrade to latency (outbox backlog) instead of errors.
* ⚠️ Extra table and relay process per service; ordering is per relay batch (stops at the first failure).
* ⚠️ Publishing is single-active per service (advisory lock): throughput of one relay (measured several hundred
  messages/s) is the ceiling for one service's outgoing events; consumers still scale with replicas.

## Türkçe özet
Olaylar iş değişikliğiyle aynı veritabanı işleminde outbox tablosuna yazılır; relay bunları sırayla yayımlar
ve yalnızca broker onayından sonra "yayımlandı" olarak işaretler. En az bir kez teslim, iş etkisinin tam olarak
bir kez gerçekleşmesini garanti etmez: relay veya tüketici çökmeleri tekrar teslimata yol açar. Tam olarak bir
kez iş etkisi yalnızca idempotent tüketicilerle (inbox tablosu + doğal benzersiz anahtarlar) sağlanır.
Birden çok worker kopyası çalıştığında servis başına bir advisory lock sayesinde aynı anda yalnızca bir relay
yayımlar; böylece aynı ödemenin sonraki bir olayı öncekinin önüne geçemez. Broker'a ulaşamayan kopya geri çekilir
ve sağlıklı bir kopya yayını devralır.
