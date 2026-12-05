# ADR-0006: Orchestrated sagas over Kafka / Kafka üzerinde orkestrasyonlu saga

* Status: Accepted · Date: 2026-12-05

## Context
A transfer spans four databases (payment, account, ledger, fraud). 2PC is unavailable and undesirable.

## Decision
A dedicated **Transaction Orchestrator** owns an explicit, persisted state machine per payment
(`sagas`, `saga_steps`). It sends commands through its outbox and advances on replies. Each step has a
defined compensation (release reservation, post reversal entry). Replies are matched by `(saga_id, step)`;
stale or duplicated replies are ignored. Timed-out steps are re-sent with an identical payload (participants
are idempotent by natural key) using exponential backoff; after the maximum attempts the saga becomes
`STUCK` and is surfaced by reconciliation and the UI (admin can resume). Fraud `REVIEW` parks the saga until an
analyst decides.

## Why orchestration rather than choreography
* The money flow is the most important business process – it should be readable in one place.
* Compensation order matters (reverse ledger before releasing a reservation); a central coordinator makes it explicit.
* The lifecycle visualization and stuck-workflow detection need a single source of saga state.
* Choreography would spread the state machine across services and make "where is payment X?" a distributed query.

## Consequences
* ✅ Recoverable after restarts, explicit compensations, observable step log.
* ⚠️ The orchestrator is a critical component (scale by partitions; state is in PostgreSQL).
* ⚠️ Timeouts never imply failure for the ledger step – the saga resends and the ledger's unique reference decides.

## Türkçe özet
Ödeme başına kalıcı ve açık bir durum makinesine sahip özel bir orkestratör servis kullanılır. Komutlar outbox
üzerinden gönderilir, yanıtlar `(saga_id, step)` ile eşleştirilir; zaman aşımında aynı komut yeniden gönderilir,
azami denemeden sonra saga `STUCK` olur ve raporlanır. Para akışının tek bir yerde okunabilir olması, telafi
sırasının açık olması ve yaşam döngüsü görselleştirmesi nedeniyle koreografi yerine orkestrasyon seçilmiştir.
