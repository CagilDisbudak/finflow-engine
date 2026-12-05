# ADR-0002: Double-entry bookkeeping as the financial source of truth / Finansal doğruluk kaynağı olarak çift taraflı defter

* Status: Accepted · Date: 2026-12-05

## Context
A balance column that is incremented and decremented cannot explain *why* it has its value, cannot be
audited, and silently absorbs bugs. Regulated institutions reconcile against a journal.

## Decision
The Ledger Service keeps an append-only journal: every posting is a `journal_entry` with ≥ 2
`journal_lines` whose debits equal credits per currency. Customer accounts are credit-normal liabilities;
simulated cash is a debit-normal asset (`SYSTEM:CASH:<CUR>`). Enforcement is layered:
1. Application validation (balanced, positive, single currency, known accounts).
2. Database: `CHECK (amount > 0)`, `UNIQUE(reference)`, `UNIQUE(reverses_entry_id)`, a deferred constraint
   trigger that rejects unbalanced entries at commit, and triggers that forbid `UPDATE`/`DELETE`.
3. Reversals are new compensating entries referencing the original; nothing is ever edited.
4. Money uses `NUMERIC(20,4)` / `Decimal`; floats are rejected at every boundary.

## Consequences
* ✅ Σdebits = Σcredits is a checkable invariant (trial balance), verified continuously by reconciliation.
* ✅ Full audit history: every balance is derivable from lines; corrections are visible.
* ⚠️ More rows and joins than a balance column; mitigated by a per-account balance projection updated in the
  same transaction under row locks.

## Türkçe özet
Defter servisi yalnızca eklenebilir bir yevmiye tutar: her kayıt para birimi bazında borç = alacak olan en az
iki satırdan oluşur. Uygulama doğrulaması, CHECK/UNIQUE kısıtları, commit anında dengeyi kontrol eden
ertelenmiş tetikleyici ve UPDATE/DELETE'i yasaklayan tetikleyicilerle katmanlı olarak korunur. Ters kayıtlar
yeni telafi kayıtlarıdır; hiçbir kayıt değiştirilmez.
