# ADR-0008: How FinFlow prevents double spending / Çift harcamanın önlenmesi

* Status: Accepted · Date: 2026-12-05

## Threats
Concurrent withdrawals on one account, client retries, duplicated Kafka messages, re-sent saga commands,
crashes between steps, and replays of old events.

## Defences (layered)
1. **Idempotency keys** (ADR-0004): a retried request cannot create a second payment.
2. **Reservation with row locks**: the Account Service locks the account row (`SELECT … FOR UPDATE`), checks
   `available − amount ≥ −overdraft_limit`, and moves the amount to `reserved_balance` in one transaction. A CHECK
   constraint makes a negative balance impossible even if application code were wrong.
3. **Unique operation ids**: `funds_reservations.operation_id` is unique; capture/release are conditional
   transitions (`RESERVED → CAPTURED | RELEASED`) so a reservation can be consumed once.
4. **Unique ledger references**: `PAY-<payment_id>` can be posted once; `reverses_entry_id` is unique.
5. **Ledger-side balance check**: the ledger independently refuses to drive a non-negative account below zero.
6. **Idempotent consumers**: inbox table + natural keys, so duplicates and re-sent commands re-emit the original
   outcome instead of acting twice.
7. **Saga reply matching** by `(saga_id, step)`: stale or replayed replies cannot advance a saga.
8. **Reconciliation** continuously proves account balances equal ledger balances and that every completed payment
   has exactly one posting.

## Evidence
* Account Service concurrency test: 20 simultaneous reservations against 1,000.00 → exactly 10 succeed.
* Ledger concurrency and Hypothesis property tests: random concurrent postings never break invariants.
* Payment idempotency concurrency test: ≥ 20 simultaneous identical requests → one payment.
* End-to-end `scripts/e2e_check.py` and the `concurrent-withdrawals` simulation scenario.

## Türkçe özet
Çift harcama katmanlı olarak engellenir: idempotency anahtarları, satır kilitli rezervasyon ve CHECK kısıtları,
benzersiz `operation_id` ve defter referansları, defter tarafında bağımsız bakiye kontrolü, idempotent
tüketiciler, `(saga_id, step)` ile yanıt eşleştirme ve sürekli mutabakat. Eşzamanlılık testleri ve uçtan uca
senaryolar bu garantileri doğrular.
