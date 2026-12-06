# ADR-0010: CDC as an alternative outbox publisher, and an event-sourced read model / Alternatif outbox yayımlayıcısı olarak CDC ve olay kaynaklı okuma modeli

* Status: Accepted · Date: 2026-12-06

## Context
**Polling relay.** The relay (ADR-0003, ADR-0009) polls `outbox_messages` every 250 ms. It is simple and works
with any database. Its drawbacks:

* it adds load to the database;
* it needs an advisory lock and a hold-back rule to keep per-key order;
* it waits up to 250 ms on every hop of a saga.

**Read models.** The reporting read models are *state* projections: each event updates a row. They can only answer
"what is the state now". They cannot answer "what was the balance of this account last Tuesday at 14:00". The event
log that could answer it is purged after 14 days.

## Decision
### CDC (Debezium) – `docker-compose.cdc.yml`, `make cdc-up` / `make cdc-down`
**How it publishes.**
* Postgres runs with `wal_level=logical`.
* Kafka Connect runs one Debezium 3.4 PostgreSQL connector per service database. It uses the `pgoutput` plugin
  and a filtered publication that contains only the outbox and a heartbeat table.
* The **Outbox Event Router** writes each row's `payload` (the envelope) to the topic named in its `topic` column,
  keyed by `message_key`.
* WAL order is commit order, so per-key order needs no lock.

**The relay becomes a sweeper (`OUTBOX_PUBLISHER=cdc`).**
* `run_once()` no longer publishes. Each tick, one statement records the current WAL position and the ids of every
  committed `PENDING` row; that statement's snapshot guarantees each listed row committed before that position.
* When the connector's replication slot has *confirmed* that position, those rows become `PUBLISHED`. Debezium
  confirms only after Kafka Connect has committed the offsets, which happens after the broker acknowledged the
  records.
* Outbox stats, the `outbox_backlog` reconciliation check and the admin CLI therefore keep working unchanged.

**Handover without a gap.**
* On its first start the connector snapshots only the rows that are still `PENDING` (`snapshot.mode=initial` with a
  select override). This snapshot is coordinated with the slot's creation, then the connector streams every later
  commit.
* Rows the old relay published during the switch arrive twice; consumers are idempotent.
* `make cdc-down` stops the connectors, deletes their offsets, removes them and drops the slots. Postgres refuses to
  start with `wal_level=replica` while a logical slot exists, and an unread slot keeps WAL forever. Even so,
  `max_slot_wal_keep_size=2GB` caps how much WAL one slot can hold.

**Heartbeats.** A heartbeat row, updated every 5 s, lets Debezium confirm WAL positions of databases with little
outbox traffic. A `Filter` transform drops these heartbeat records.

**Measured on the same stack** (20 sequential transfers, ~10 hops each; median / p90):

| Publisher | Median | p90 |
|---|---|---|
| Relay | 1.67 s | 2.08 s |
| CDC, Debezium default (`poll.interval.ms` = 500) | 6.12 s | 6.96 s |
| CDC, `poll.interval.ms` = 50 | **0.84 s** | 0.94 s |

**Verification.**
* `scripts/cdc_check.py`, 20 checks:
  * connectors and slots are healthy;
  * a transfer completes;
  * its record carries the Outbox Event Router headers;
  * the sweeper marks the rows `PUBLISHED`;
  * no outbox keeps old `PENDING` rows.
* The e2e checks pass 39/39 in CDC mode.
* The handover was tested by stopping the payment relay, creating a transfer, then enabling CDC: the snapshot
  published the transfer's `payment.requested` row (the record carried Debezium's headers).

**Not available in CDC mode:** the relay chaos flags, the producer's Kafka transactions, and the
`traceparent` / schema-registry headers. Exactly-once source support in Kafka Connect is left for later.

### Event-sourced account read model (reporting)
**Stream.** `account.*` and `funds.*` events become account-level facts:
`OPENED`, `STATUS`, `RESERVED`, `RELEASED`, `DEBITED`, `CREDITED`.

* Facts are appended to `account_events` with a gapless `seq` per account. The stream head row is locked while
  appending.
* Appends are idempotent: a source event can add at most one fact of each kind per account.
* This store is permanent; the 14-day retention applies only to the event log.

**State is a fold.**
* `available` and `reserved` are sums, so the result does not depend on the order in which Kafka delivers events
  from different topics.
* The status is last-writer-wins by event time.

**Snapshots.** Every 25 events the folded state is stored. The current state is the latest snapshot plus at most 24
later events.

**Time travel.** `GET /api/v1/reports/accounts/{id}/state?at=…` uses the latest snapshot whose events all happened
before `at`. It then replays later events with `occurred_at <= at`. A snapshot can contain an event that happened
after `at` but arrived earlier, so the "events all before `at`" rule matters.

**Other endpoints and tools.**
* `GET …/events` returns the stream.
* `manage.py account_streams backfill|snapshots|stats`. The worker backfills from the event log on its first start.

**Proof.** The new reconciliation check `event_sourced_balances` compares, for every account, latest snapshot +
later events (one SQL query) with the account service's balances.
* A difference on an account with an in-flight payment is LOW.
* Any other difference is HIGH: an event was lost or folded wrongly.

**What the check found on the live stack.**
1. *A folding bug.* The first version deduplicated facts by event id, and 120 of 573 accounts disagreed. A saga
   re-sends a timed-out command with a **new event id**; the idempotent account service applies the movement once
   but replies again, also with a new event id. Facts are now identified by their business operation
   (`op:<operation_id>`). After the fix 90,591 facts remained (27k fewer).
2. *Lost history.* 40 accounts still disagreed. The reporting service had recorded no events for
   2026-12-06 08:16–08:48, during the Kafka OOM incident, when the topics were recreated. That window existed in
   no event source any more.

**Correcting lost history.**
* An event-sourced model is never rewritten. An operator appends an `ADJUSTED` fact with a reason:
  `manage.py account_streams correct --report <id> --reason "…" [--apply]`. It is a dry run by default and
  idempotent per report.
* The 40 corrections netted to exactly 0.00, as internal transfers should. Afterwards all 8 checks passed on 577
  accounts, including after a full e2e run.

## Consequences
* ✅ CDC removes polling, the advisory lock and most per-hop latency. The relay remains the default because it
  needs no logical replication, no extra JVM (~600–900 MB) and no slot to operate.
* ✅ Balances can be inspected at any point in time, and the event-sourced model is checked against the source of
  truth on every reconciliation run.
* ⚠️ Replication slots are an operational risk: an unread slot retains WAL. Mitigations are
  `max_slot_wal_keep_size`, `make cdc-down` and the slot-lag check in `cdc_check.py`.
* ⚠️ The event-sourced model is eventually consistent. Appends lock one row per account, which can deadlock between
  reporting replicas that lock the same accounts in different orders. The batch's savepoint then fails and the
  event goes through the retry topic. The same trade-off already applies to the other projections.

## Türkçe özet
**CDC:**
* `docker-compose.cdc.yml` ile Debezium her servis veritabanının outbox'ını WAL'dan okur ve Outbox Event Router
  satırları doğru topic'e yazar.
* Relay yayımlamayı bırakır ve bir süpürücüye dönüşür: replikasyon slotunun onayladığı satırları `PUBLISHED`
  olarak işaretler. Bu yüzden backlog ve mutabakat değişmeden çalışır.
* Geçişte boşluk kalmaz: bağlayıcı ilk açılışta hâlâ PENDING olan satırları yayımlar.
* Ölçüm: medyan transfer süresi relay ile 1,67 sn, Debezium varsayılanıyla 6,12 sn, `poll.interval.ms=50` ile
  0,84 sn.

**Olay kaynaklı hesap modeli:**
* Hesap olguları kalıcı bir akışa eklenir; durum bu akışın katlanmasıdır.
* Her 25 olayda anlık görüntü alınır.
* `?at=` ile bakiyenin geçmişteki herhangi bir andaki hâli görülebilir.
* Yeni mutabakat kontrolü `event_sourced_balances`, modeli her çalıştırmada hesap servisiyle karşılaştırır.
* Kontrol iki şey buldu:
  1. Bir katlama hatası: yeniden gönderilen komutların yanıtları iki kez sayılıyordu. Artık tekilleştirme
     `operation_id` ile yapılıyor.
  2. 40 hesapta, 2026-12-06'daki Kafka OOM olayında kaybolan geçmiş. Bu geçmiş, gerekçeli ve idempotent bir
     `ADJUSTED` olgusuyla düzeltildi; düzeltmelerin toplamı 0,00. Ardından 8 kontrolün hepsi geçti.
