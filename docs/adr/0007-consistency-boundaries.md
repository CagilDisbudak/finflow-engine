# ADR-0007: Strong vs eventual consistency boundaries / Güçlü ve nihai tutarlılık sınırları

* Status: Accepted · Date: 2026-12-05

## Decision
| Area | Consistency | Mechanism |
|---|---|---|
| A ledger posting and all its lines | Strong (ACID, single DB) | One transaction, row locks ordered by id, deferred balance trigger |
| Reserve / capture / release / credit | Strong (single DB) | `SELECT … FOR UPDATE`, CHECK constraints, unique `operation_id` |
| Payment creation + idempotency key + outbox | Strong | One transaction |
| Saga state + next command | Strong | One transaction (outbox) |
| Payment status seen by the client | Eventual (seconds) | Asynchronous saga; `202 Accepted` + polling |
| Account balance vs ledger balance | Eventual, reconciled | Saga converges; reconciliation proves equality |
| Reporting, dashboards, statements, event explorer, fraud features, notifications | Eventual | Kafka projections |

* Isolation: PostgreSQL `READ COMMITTED` + explicit row locks for money mutations (cheaper and as safe as
  `SERIALIZABLE` for these access patterns, proven by concurrency tests); reconciliation reads use `REPEATABLE READ`.
* A single balanced posting is **never** split across databases.

## Türkçe özet
Para hareketinin kendisi (defter kaydı, rezervasyon/tahsil, ödeme oluşturma, saga durumu) tek veritabanı
içinde güçlü tutarlıdır. Servisler arası durum, raporlar, bildirimler ve projeksiyonlar nihai tutarlıdır ve
mutabakat ile doğrulanır. Dengeli bir kayıt asla birden fazla veritabanına bölünmez.
