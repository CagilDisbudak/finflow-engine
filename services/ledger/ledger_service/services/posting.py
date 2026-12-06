"""Atomic double-entry posting and compensating reversals (INV-1, INV-3, INV-4, INV-5, INV-12).

Atomik çift taraflı kayıt ve telafi edici ters kayıtlar (INV-1, INV-3, INV-4, INV-5, INV-12).

Every public function runs inside the caller's transaction and writes nothing until all business rules
passed, so a :class:`PostingRejected` leaves the session clean (the caller may still write a
``ledger.posting_failed`` reply in the same transaction).
Her fonksiyon çağıranın veritabanı işlemi içinde çalışır ve tüm iş kuralları geçilene kadar hiçbir şey
yazmaz; böylece :class:`PostingRejected` oturumu temiz bırakır.

Algorithm / Algoritma:
1. Pure validation (≥ 2 lines, positive amounts, balanced, one currency). / Saf doğrulama.
2. Fast idempotency path: an entry with the same ``reference`` → replay (same content) or
   ``REFERENCE_CONFLICT``. / Hızlı idempotency yolu.
3. ``SELECT … FOR UPDATE`` on all involved ledger accounts ordered by id (deadlock-free).
   / Hesaplar id sırasıyla kilitlenir (deadlock yok).
4. Re-check the reference under the locks (a concurrent duplicate touching the same accounts has
   committed by now). / Kilit altında referans yeniden kontrol edilir.
5. Plan balances, reject ``INSUFFICIENT_FUNDS``, then insert the entry + lines and update balances.
   / Bakiyeler planlanır, yetersiz bakiye reddedilir, sonra kayıt ve satırlar eklenir.
The deferred ``check_entry_balanced`` trigger re-verifies INV-1 at commit.
Ertelenmiş ``check_entry_balanced`` tetikleyicisi INV-1'i commit anında tekrar doğrular.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from finflow_common.events.schemas import Direction, EntryType
from sqlalchemy.orm import Session

from ledger_service.domain.posting import (
    AccountState,
    EntrySpec,
    FailureCode,
    LineSpec,
    PostingRejected,
    UnknownAccount,
    content_key,
    line_currency,
    plan_posting,
    reversal_lines,
    truncate_description,
    validate_entry,
)
from ledger_service.models import JournalEntry, JournalLine, LedgerAccount
from ledger_service.repositories import LedgerRepository


@dataclass(frozen=True)
class PostedLineView:
    line_no: int
    account_ref: str
    ledger_account_id: uuid.UUID
    customer_id: uuid.UUID | None
    direction: Direction
    amount: Decimal
    balance_after: Decimal
    currency: str | None = None


@dataclass(frozen=True)
class PostingResult:
    """Outcome of a successful (or replayed) posting. / Başarılı (veya yeniden gönderilen) kaydın sonucu."""

    entry_id: uuid.UUID
    reference: str
    entry_type: EntryType
    currency: str
    payment_id: uuid.UUID | None
    posted_at: datetime
    reverses_reference: str | None
    lines: tuple[PostedLineView, ...]
    #: ``True`` when the entry already existed (idempotent re-post). / Kayıt zaten vardı.
    replayed: bool


def _result(entry: JournalEntry, *, replayed: bool, reverses_reference: str | None = None) -> PostingResult:
    return PostingResult(
        entry_id=entry.id,
        reference=entry.reference,
        entry_type=EntryType(entry.entry_type),
        currency=entry.currency,
        payment_id=entry.payment_id,
        posted_at=entry.posted_at,
        reverses_reference=reverses_reference if reverses_reference is not None else (
            entry.reverses.reference if entry.reverses_entry_id is not None and entry.reverses is not None else None
        ),
        lines=tuple(
            PostedLineView(
                line_no=line.line_no,
                account_ref=line.ledger_account.account_ref,
                ledger_account_id=line.ledger_account_id,
                customer_id=line.ledger_account.customer_id,
                direction=Direction(line.direction),
                amount=line.amount,
                balance_after=line.balance_after,
                currency=line.currency,
            )
            for line in entry.lines
        ),
        replayed=replayed,
    )


def _stored_lines(entry: JournalEntry) -> tuple[LineSpec, ...]:
    return tuple(
        LineSpec(account_ref=line.ledger_account.account_ref, direction=Direction(line.direction), amount=line.amount,
                 currency=line.currency if line.currency != entry.currency else None)
        for line in entry.lines
    )


def _replay_or_conflict(existing: JournalEntry, spec: EntrySpec) -> PostingResult:
    """Idempotency by natural key (INV-4): same content → replay, different content → conflict.

    Doğal anahtarla idempotency (INV-4): aynı içerik → yeniden gönderim, farklı içerik → çakışma.
    """
    stored = content_key(existing.entry_type, existing.currency, existing.payment_id, _stored_lines(existing))
    requested = content_key(spec.entry_type, spec.currency, spec.payment_id, spec.lines)
    if stored != requested:
        raise PostingRejected(
            FailureCode.REFERENCE_CONFLICT,
            f"Reference {spec.reference} was already posted with different content",
            {"reference": spec.reference, "entry_id": str(existing.id)},
        )
    return _result(existing, replayed=True)


def _apply(
    session: Session,
    spec: EntrySpec,
    accounts: dict[str, LedgerAccount],
    *,
    reverses: JournalEntry | None = None,
) -> PostingResult:
    """Plan, then write entry + lines + balance deltas. Caller holds the row locks.

    Planla, sonra kayıt + satırlar + bakiye farklarını yaz. Satır kilitleri çağırandadır.
    """
    states = {
        ref: AccountState(
            account_ref=ref,
            normal_side=Direction(acc.normal_side),
            allow_negative=acc.allow_negative,
            balance=acc.balance,
            currency=acc.currency,
        )
        for ref, acc in accounts.items()
    }
    plan = plan_posting(states, spec.currency, spec.lines)  # raises CURRENCY_MISMATCH / INSUFFICIENT_FUNDS

    entry = JournalEntry(
        id=uuid.uuid4(),
        reference=spec.reference,
        entry_type=str(spec.entry_type),
        payment_id=spec.payment_id,
        currency=spec.currency,
        description=truncate_description(spec.description),
        reverses_entry_id=reverses.id if reverses is not None else None,
        correlation_id=spec.correlation_id[:64] if spec.correlation_id else None,
    )
    for line_no, (line, balance_after) in enumerate(zip(spec.lines, plan.balance_after, strict=True), start=1):
        entry.lines.append(
            JournalLine(
                line_no=line_no,
                ledger_account=accounts[line.account_ref],
                direction=str(line.direction),
                amount=line.amount,
                currency=line_currency(spec.currency, line),
                balance_after=balance_after,
            )
        )
    # Balance deltas on the locked rows; the CHECK constraint is a second line of defence (INV-12).
    # Kilitli satırlara bakiye farkları uygulanır; CHECK kısıtı ikinci savunma hattıdır (INV-12).
    for ref, new_balance in plan.final_balances.items():
        account = accounts[ref]
        account.balance = new_balance
        account.version = account.version + 1
    session.add(entry)
    session.flush()
    return _result(entry, replayed=False, reverses_reference=reverses.reference if reverses is not None else None)


def post_entry(session: Session, spec: EntrySpec) -> PostingResult:
    """Post a balanced journal entry atomically and idempotently (by ``reference``).

    Dengeli bir yevmiye kaydını atomik ve (``reference`` ile) idempotent olarak işler.

    Raises :class:`UnknownAccount` (a :class:`PostingRejected`) when an ``account_ref`` has no ledger account,
    and :class:`PostingRejected` for every other business rule violation.
    """
    validate_entry(spec)
    if spec.entry_type == EntryType.REVERSAL:
        # A REVERSAL must reference its original (INV-5) → only via post_reversal.
        # Ters kayıt orijinaline bağlı olmalıdır (INV-5) → yalnızca post_reversal ile.
        raise PostingRejected(FailureCode.INVALID_ENTRY,
                              "REVERSAL entries must be posted with ledger.post_reversal")
    repo = LedgerRepository(session)

    existing = repo.get_entry_by_reference(spec.reference)
    if existing is not None:
        return _replay_or_conflict(existing, spec)

    accounts = repo.lock_accounts(spec.account_refs)
    missing = set(spec.account_refs) - set(accounts)
    if missing:
        raise UnknownAccount(missing)

    # Re-check under the locks: a concurrent post of the same reference has committed by now.
    # Kilit altında yeniden kontrol: aynı referansın eşzamanlı kaydı artık commit edilmiştir.
    existing = repo.get_entry_by_reference(spec.reference)
    if existing is not None:
        return _replay_or_conflict(existing, spec)

    return _apply(session, spec, accounts)


def post_reversal(
    session: Session,
    *,
    reference: str,
    original_reference: str,
    payment_id: uuid.UUID | None = None,
    reason: str | None = None,
    correlation_id: str | None = None,
) -> PostingResult:
    """Post the compensating entry of ``original_reference`` (mirrored lines); at most once (INV-5).

    ``original_reference`` kaydının telafi kaydını (ters satırlar) en fazla bir kez işler (INV-5).
    If the original is already reversed the existing reversal is returned (``replayed=True``).
    Orijinal zaten ters çevrildiyse mevcut ters kayıt döner.
    """
    if not reference or len(reference) > 100:
        raise PostingRejected(FailureCode.INVALID_ENTRY, "Reversal reference must be 1-100 characters")
    repo = LedgerRepository(session)

    original = repo.get_entry_by_reference(original_reference)
    if original is None:
        raise PostingRejected(
            FailureCode.ORIGINAL_NOT_FOUND,
            f"No journal entry with reference {original_reference}",
            {"original_reference": original_reference},
        )

    def _existing_reversal() -> PostingResult | None:
        by_reference = repo.get_entry_by_reference(reference)
        if by_reference is not None:
            if by_reference.reverses_entry_id != original.id:
                raise PostingRejected(
                    FailureCode.REFERENCE_CONFLICT,
                    f"Reference {reference} is already used by another entry",
                    {"reference": reference, "entry_id": str(by_reference.id)},
                )
            return _result(by_reference, replayed=True, reverses_reference=original.reference)
        already = repo.get_reversal_of(original.id)
        if already is not None:
            return _result(already, replayed=True, reverses_reference=original.reference)
        return None

    found = _existing_reversal()
    if found is not None:
        return found
    if original.entry_type == EntryType.REVERSAL:
        raise PostingRejected(
            FailureCode.INVALID_REVERSAL,
            f"Entry {original_reference} is itself a reversal and cannot be reversed",
            {"original_reference": original_reference},
        )

    original_lines = _stored_lines(original)
    spec = EntrySpec(
        reference=reference,
        entry_type=EntryType.REVERSAL,
        currency=original.currency,
        lines=reversal_lines(original_lines),
        payment_id=payment_id or original.payment_id,
        description=reason or f"Reversal of {original.reference}",
        correlation_id=correlation_id,
    )
    validate_entry(spec)

    accounts = repo.lock_accounts(spec.account_refs)
    # Re-check under the locks (concurrent reversal of the same original). / Kilit altında yeniden kontrol.
    found = _existing_reversal()
    if found is not None:
        return found
    return _apply(session, spec, accounts, reverses=original)
