"""Pure double-entry rules: validation, balance arithmetic, reversal and idempotency keys (no I/O).

Saf çift taraflı muhasebe kuralları: doğrulama, bakiye aritmetiği, ters kayıt ve idempotency anahtarları
(G/Ç yok).

Balance convention / Bakiye kuralı (ARCHITECTURE §9):
* ``CREDIT``-normal accounts (customer liabilities): ``balance = Σcredits − Σdebits``.
  ``CREDIT`` yönlü hesaplar (müşteri yükümlülükleri): ``bakiye = Σalacak − Σborç``.
* ``DEBIT``-normal accounts (system cash assets): ``balance = Σdebits − Σcredits``.
  ``DEBIT`` yönlü hesaplar (sistem kasa varlıkları): ``bakiye = Σborç − Σalacak``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from finflow_common.events.schemas import Direction, EntryType
from finflow_common.money import CURRENCY_EXPONENT, MAX_AMOUNT, MoneyError, format_amount, validate_currency

ZERO = Decimal("0")
#: Storage precision of NUMERIC(20,4). / NUMERIC(20,4) saklama hassasiyeti.
STORAGE_QUANTUM = Decimal("0.0001")
MAX_REFERENCE_LENGTH = 100
MAX_DESCRIPTION_LENGTH = 500
MIN_LINES = 2


class AccountClass(StrEnum):
    LIABILITY = "LIABILITY"
    ASSET = "ASSET"
    INCOME = "INCOME"  # FX spread revenue and revaluation P&L / kur geliri ve değerleme kâr/zararı


class FailureCode(StrEnum):
    """Stable ``reason_code`` values of ``ledger.posting_failed``. / Kararlı hata kodları."""

    INVALID_ENTRY = "INVALID_ENTRY"
    TOO_FEW_LINES = "TOO_FEW_LINES"
    INVALID_AMOUNT = "INVALID_AMOUNT"
    UNBALANCED_ENTRY = "UNBALANCED_ENTRY"
    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS"
    REFERENCE_CONFLICT = "REFERENCE_CONFLICT"
    UNKNOWN_ACCOUNT = "UNKNOWN_ACCOUNT"
    ORIGINAL_NOT_FOUND = "ORIGINAL_NOT_FOUND"
    INVALID_REVERSAL = "INVALID_REVERSAL"


class PostingRejected(Exception):  # noqa: N818 - domain outcome, not a programming error
    """A posting was rejected by a business rule (nothing was written). / Kayıt iş kuralıyla reddedildi."""

    def __init__(self, code: FailureCode, reason: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {reason}")
        self.code = code
        self.reason = reason
        self.details = details or {}


class UnknownAccount(PostingRejected):
    """One or more ``account_ref`` values have no ledger account (yet). / Defter hesabı (henüz) yok."""

    def __init__(self, refs: Iterable[str]) -> None:
        self.refs = sorted(set(refs))
        super().__init__(
            FailureCode.UNKNOWN_ACCOUNT,
            f"Unknown ledger account(s): {', '.join(self.refs)}",
            {"account_refs": self.refs},
        )


@dataclass(frozen=True)
class LineSpec:
    """One requested journal line. / İstenen tek bir yevmiye satırı."""

    account_ref: str
    direction: Direction
    amount: Decimal
    currency: str | None = None  # None → the entry currency (cross-currency entries set it per line)


def line_currency(entry_currency: str, line: LineSpec) -> str:
    """Effective currency of a line. / Satırın etkin para birimi."""
    return line.currency or entry_currency


@dataclass(frozen=True)
class EntrySpec:
    """A requested journal entry (validated by :func:`validate_entry`). / İstenen yevmiye kaydı."""

    reference: str
    entry_type: EntryType
    currency: str
    lines: tuple[LineSpec, ...]
    payment_id: uuid.UUID | None = None
    description: str | None = None
    correlation_id: str | None = None

    @property
    def account_refs(self) -> list[str]:
        """Distinct account refs in first-seen order. / Tekil hesap referansları."""
        return list(dict.fromkeys(line.account_ref for line in self.lines))


@dataclass(frozen=True)
class AccountState:
    """Snapshot of a (locked) ledger account used for planning. / Planlama için kilitli hesap görüntüsü."""

    account_ref: str
    normal_side: Direction
    allow_negative: bool
    balance: Decimal
    currency: str


@dataclass(frozen=True)
class PostingPlan:
    """Result of :func:`plan_posting`. / :func:`plan_posting` sonucu.

    ``balance_after[i]`` is the running balance of line *i*'s account right after that line;
    ``final_balances`` holds the new balance of every touched account.
    """

    balance_after: tuple[Decimal, ...]
    final_balances: dict[str, Decimal] = field(default_factory=dict)


# ------------------------------------------------------------------------------------------- rules
def totals(lines: Iterable[LineSpec]) -> tuple[Decimal, Decimal]:
    """Return ``(Σdebits, Σcredits)`` (single-currency use). / ``(Σborç, Σalacak)`` döner."""
    debits = credits = ZERO
    for line in lines:
        if line.direction == Direction.DEBIT:
            debits += line.amount
        else:
            credits += line.amount
    return debits, credits


def totals_by_currency(entry_currency: str, lines: Iterable[LineSpec]) -> dict[str, tuple[Decimal, Decimal]]:
    """``{currency: (Σdebits, Σcredits)}`` – an entry must balance in every currency it touches (INV-1).

    Kayıt dokunduğu her para biriminde ayrı ayrı dengeli olmalıdır (INV-1)."""
    out: dict[str, list[Decimal]] = {}
    for line in lines:
        bucket = out.setdefault(line_currency(entry_currency, line), [ZERO, ZERO])
        bucket[0 if line.direction == Direction.DEBIT else 1] += line.amount
    return {code: (d, c) for code, (d, c) in out.items()}


def validate_entry(spec: EntrySpec) -> None:
    """Validate an entry before touching the database (INV-1). Raises :class:`PostingRejected`.

    Kaydı veritabanına dokunmadan önce doğrular (INV-1): en az iki satır, pozitif tutarlar, desteklenen para
    birimleri ve her para biriminde Σborç = Σalacak (dövizli kayıtlarda satır başına para birimi).
    """
    reference = (spec.reference or "").strip()
    if not reference or len(reference) > MAX_REFERENCE_LENGTH or reference != spec.reference:
        raise PostingRejected(FailureCode.INVALID_ENTRY,
                              f"Reference must be 1-{MAX_REFERENCE_LENGTH} characters without surrounding spaces")
    try:
        EntryType(spec.entry_type)
    except ValueError as exc:
        raise PostingRejected(FailureCode.INVALID_ENTRY, f"Unknown entry type {spec.entry_type!r}") from exc
    try:
        currency = validate_currency(spec.currency)
    except MoneyError as exc:
        raise PostingRejected(FailureCode.CURRENCY_MISMATCH, str(exc)) from exc
    if currency != spec.currency:
        raise PostingRejected(FailureCode.CURRENCY_MISMATCH, "Currency must be an upper-case ISO code")
    if len(spec.lines) < MIN_LINES:
        raise PostingRejected(FailureCode.TOO_FEW_LINES,
                              f"A journal entry needs at least {MIN_LINES} lines, got {len(spec.lines)}")
    for index, line in enumerate(spec.lines, start=1):
        if not line.account_ref or len(line.account_ref) > 64:
            raise PostingRejected(FailureCode.INVALID_ENTRY, f"Line {index}: invalid account_ref")
        try:
            Direction(line.direction)
        except ValueError as exc:
            raise PostingRejected(FailureCode.INVALID_ENTRY, f"Line {index}: invalid direction") from exc
        if line.currency is not None:
            try:
                if validate_currency(line.currency) != line.currency:
                    raise MoneyError("Currency must be an upper-case ISO code")
            except MoneyError as exc:
                raise PostingRejected(FailureCode.CURRENCY_MISMATCH, f"Line {index}: {exc}") from exc
        line_ccy = line_currency(currency, line)
        quantum = Decimal(1).scaleb(-CURRENCY_EXPONENT[line_ccy])
        amount = line.amount
        # Money is Decimal only – floats would silently lose cents. / Para yalnızca Decimal'dir.
        if not isinstance(amount, Decimal) or not amount.is_finite():
            raise PostingRejected(FailureCode.INVALID_AMOUNT, f"Line {index}: amount must be a finite Decimal")
        if amount <= ZERO:
            raise PostingRejected(FailureCode.INVALID_AMOUNT, f"Line {index}: amount must be greater than zero")
        if amount > MAX_AMOUNT:
            raise PostingRejected(FailureCode.INVALID_AMOUNT, f"Line {index}: amount exceeds the maximum")
        if amount != amount.quantize(quantum):
            raise PostingRejected(FailureCode.INVALID_AMOUNT,
                                  f"Line {index}: amount has more decimals than {line_ccy} allows")
    by_currency = totals_by_currency(currency, spec.lines)
    if currency not in by_currency:
        raise PostingRejected(FailureCode.CURRENCY_MISMATCH,
                              f"No line is in the entry currency {currency}", {"entry_currency": currency})
    for code, (debits, credits) in sorted(by_currency.items()):
        if debits != credits:
            suffix = f" in {code}" if len(by_currency) > 1 else ""
            raise PostingRejected(
                FailureCode.UNBALANCED_ENTRY,
                f"Debits ({format_amount(debits)}) must equal credits ({format_amount(credits)}){suffix}",
                {"currency": code, "total_debits": format_amount(debits), "total_credits": format_amount(credits)},
            )


def balance_delta(normal_side: Direction, direction: Direction, amount: Decimal) -> Decimal:
    """Signed effect of one line on an account balance. / Tek satırın bakiyeye işaretli etkisi.

    A line on the account's normal side increases the balance, the opposite side decreases it.
    Hesabın normal tarafındaki satır bakiyeyi artırır, karşı taraftaki azaltır.
    """
    return amount if Direction(direction) is Direction(normal_side) else -amount


def plan_posting(accounts: Mapping[str, AccountState], currency: str, lines: Sequence[LineSpec]) -> PostingPlan:
    """Compute running and final balances; enforce currency and non-negative rules (INV-12).

    Ara ve son bakiyeleri hesaplar; para birimi ve negatif olmama kurallarını uygular (INV-12).
    ``accounts`` must contain every ``account_ref`` of ``lines`` (the caller holds row locks on them).
    """
    missing = {line.account_ref for line in lines} - set(accounts)
    if missing:
        raise UnknownAccount(missing)
    for line in lines:
        account = accounts[line.account_ref]
        expected = line_currency(currency, line)
        if account.currency != expected:
            raise PostingRejected(
                FailureCode.CURRENCY_MISMATCH,
                f"Ledger account {line.account_ref} is in {account.currency}, line is in {expected}",
                {"account_ref": line.account_ref, "account_currency": account.currency, "entry_currency": expected},
            )
    running: dict[str, Decimal] = {}
    after: list[Decimal] = []
    for line in lines:
        account = accounts[line.account_ref]
        current = running.get(line.account_ref, account.balance)
        current += balance_delta(account.normal_side, line.direction, line.amount)
        running[line.account_ref] = current
        after.append(current)
    # INV-12: a non-negative account may never end below zero. / Negatif olamayan hesap sıfırın altına inemez.
    for ref, final in running.items():
        account = accounts[ref]
        if not account.allow_negative and final < ZERO:
            raise PostingRejected(
                FailureCode.INSUFFICIENT_FUNDS,
                f"Insufficient ledger balance on {ref}: balance {format_amount(account.balance)}, "
                f"would become {format_amount(final)}",
                {"account_ref": ref, "balance": format_amount(account.balance),
                 "balance_after": format_amount(final)},
            )
    return PostingPlan(balance_after=tuple(after), final_balances=running)


def reversal_lines(lines: Iterable[LineSpec]) -> tuple[LineSpec, ...]:
    """Mirror lines (DEBIT ↔ CREDIT) for a compensating entry. / Telafi kaydı için satırları ters çevirir."""
    return tuple(
        LineSpec(
            account_ref=line.account_ref,
            direction=Direction.CREDIT if Direction(line.direction) is Direction.DEBIT else Direction.DEBIT,
            amount=line.amount,
            currency=line.currency,
        )
        for line in lines
    )


def content_key(
    entry_type: EntryType | str,
    currency: str,
    payment_id: uuid.UUID | str | None,
    lines: Iterable[LineSpec],
) -> tuple[Any, ...]:
    """Financial content used to decide replay vs. ``REFERENCE_CONFLICT`` (line order is irrelevant).

    Yeniden gönderim mi yoksa ``REFERENCE_CONFLICT`` mi kararını veren finansal içerik (satır sırası önemsiz).
    The free-text description is intentionally excluded. / Açıklama metni bilinçli olarak hariç tutulur.
    """
    normalized = sorted(
        (line.account_ref, str(Direction(line.direction)), line.amount.quantize(STORAGE_QUANTUM),
         line_currency(currency, line))
        for line in lines
    )
    return (str(EntryType(entry_type)), currency, str(payment_id) if payment_id else None, tuple(normalized))


def truncate_description(description: str | None) -> str | None:
    if description is None:
        return None
    text = description.strip()
    return text[:MAX_DESCRIPTION_LENGTH] or None
