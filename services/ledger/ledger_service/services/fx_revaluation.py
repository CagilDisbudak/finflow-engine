"""FX revaluation: value the bank's FX positions in the base currency and book the change as unrealised P&L.

Kur değerlemesi: bankanın döviz pozisyonlarını baz para biriminde değerler, değişimi gerçekleşmemiş kâr/zarar
olarak deftere işler.

Every cross-currency transfer books the source leg against ``SYSTEM:FX:<SRC>`` and the destination leg against
``SYSTEM:FX:<DST>`` at the **mid** rate, so at trade time the positions are worth exactly zero in USD. When rates
move, the positions no longer net to zero: that difference is the unrealised FX gain/loss. A run

1. reads every ``SYSTEM:FX:<CUR>`` balance (debit-normal, signed) and values it in USD at the current rates,
2. compares the net value with what was booked so far (balance of ``SYSTEM:FX_REVAL:USD``),
3. posts the difference as a balanced USD entry ``SYSTEM:FX_REVAL:USD`` ↔ ``SYSTEM:FX_PNL:USD`` and
4. records the run (rates, positions, delta) in ``fx_revaluation_runs``.

Runs are idempotent per reference and never touch customer balances. / Müşteri bakiyelerine asla dokunmaz.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal

from finflow_common.events.envelope import new_event
from finflow_common.events.schemas import Direction, EntryType, LedgerPosted, PostedLine
from finflow_common.fx import BASE_CURRENCY, FX_PNL_REF, FX_REVALUATION_REF, base_value, fx_position_ref, validate_rates
from finflow_common.logging import get_logger
from finflow_common.money import MAX_AMOUNT, format_amount
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ledger_service import SERVICE_NAME
from ledger_service.db import messaging
from ledger_service.domain.posting import EntrySpec, LineSpec
from ledger_service.models import FxRevaluationRun, LedgerAccount
from ledger_service.services.posting import PostingResult, post_entry
from ledger_service.shards import registry

log = get_logger(__name__)
REVALUATION_LOCK_KEY = 7_428_190_355_001  # arbitrary, stable / sabit kilit anahtarı


def _balance(session: Session, ref: str) -> Decimal:
    value = session.execute(select(LedgerAccount.balance).where(LedgerAccount.account_ref == ref)).scalar()
    return Decimal(value or 0)


def _group_balance(session: Session, ref: str) -> Decimal:
    """A system account's balance summed over every ledger shard: FX positions are revalued for the whole group
    and booked in shard 0 (ADR-0015). / Sistem hesabının tüm parçalardaki toplamı; değerleme grup için yapılır."""
    total = _balance(session, ref)
    reg = registry()
    for shard in reg.ids:
        if shard:
            with reg.factory(shard)() as other:
                total += _balance(other, ref)
    return total


def positions(session: Session, rates: Mapping[str, Decimal]) -> dict[str, dict[str, str]]:
    """``{currency: {balance, base_value}}`` of every FX position account. / Döviz pozisyonları ve USD değerleri."""
    out: dict[str, dict[str, str]] = {}
    for currency in sorted(rates):
        balance = _group_balance(session, fx_position_ref(currency))
        out[currency] = {"balance": format_amount(balance, currency),
                         "base_value": format_amount(base_value(balance, currency, rates), BASE_CURRENCY)}
    return out


def revalue(session: Session, rates: Mapping[str, Decimal], *, triggered_by: str,
            now: datetime | None = None) -> FxRevaluationRun:
    """Run one revaluation inside the caller's transaction. / Çağıranın işlemi içinde bir değerleme çalıştırır."""
    rates = validate_rates(rates)
    now = now or datetime.now(UTC)
    # Serialise runs: two concurrent runs would otherwise both book the same delta.
    # Çalıştırmalar sıralanır; aksi halde iki eşzamanlı çalıştırma aynı farkı iki kez işlerdi.
    session.execute(select(func.pg_advisory_xact_lock(REVALUATION_LOCK_KEY)))
    pos = positions(session, rates)
    net = sum((Decimal(p["base_value"]) for p in pos.values()), Decimal("0"))
    booked = _balance(session, FX_REVALUATION_REF)
    delta = net - booked
    run_id = uuid.uuid4()
    reference = f"FXREV-{now:%Y%m%d%H%M%S}-{run_id.hex[:8]}"
    run = FxRevaluationRun(
        id=run_id, reference=reference, run_at=now,
        rates={c: f"{r:f}" for c, r in rates.items()}, positions=pos,
        net_position_base=net, previously_booked=booked, delta=delta, triggered_by=triggered_by[:64],
    )
    if delta != 0:
        gain = delta > 0
        amount = abs(delta)
        spec = EntrySpec(
            reference=reference,
            entry_type=EntryType.FX_REVALUATION,
            currency=BASE_CURRENCY,
            lines=(
                LineSpec(FX_REVALUATION_REF, Direction.DEBIT if gain else Direction.CREDIT, amount),
                LineSpec(FX_PNL_REF, Direction.CREDIT if gain else Direction.DEBIT, amount),
            ),
            description=f"FX revaluation: unrealised {'gain' if gain else 'loss'} {format_amount(amount)} "
                        f"{BASE_CURRENCY} / Kur değerlemesi",
        )
        result = post_entry(session, spec)
        run.entry_id = result.entry_id
        messaging.add(session, _posted_event(result))
    session.add(run)
    session.flush()
    log.info("fx_revaluation_done", reference=reference, net=str(net), booked=str(booked), delta=str(delta),
             triggered_by=triggered_by)
    return run


def _posted_event(result: PostingResult):
    payload = LedgerPosted(
        entry_id=result.entry_id, reference=result.reference, entry_type=result.entry_type,
        currency=result.currency, posted_at=result.posted_at,
        lines=[PostedLine(account_ref=line.account_ref, ledger_account_id=line.ledger_account_id,
                          customer_id=line.customer_id, direction=line.direction, amount=line.amount,
                          balance_after=line.balance_after if abs(line.balance_after) <= MAX_AMOUNT else None,
                          currency=line.currency)
               for line in result.lines],
    )
    return new_event("ledger.posted", payload, producer=SERVICE_NAME, key=result.reference)


def scheduled_run(session_factory, rates_provider) -> FxRevaluationRun | None:
    """Periodic run: only records a run when there is something to book. / Yalnızca fark varsa kayıt oluşturur."""
    rates = rates_provider()
    with session_factory.begin() as session:
        session.execute(select(func.pg_advisory_xact_lock(REVALUATION_LOCK_KEY)))
        pos = positions(session, validate_rates(rates))
        net = sum((Decimal(p["base_value"]) for p in pos.values()), Decimal("0"))
        if net == _balance(session, FX_REVALUATION_REF):
            return None
        return revalue(session, rates, triggered_by="scheduler")


def recent_runs(session: Session, limit: int = 50) -> list[FxRevaluationRun]:
    return list(session.execute(
        select(FxRevaluationRun).order_by(FxRevaluationRun.run_at.desc()).limit(limit)).scalars())
