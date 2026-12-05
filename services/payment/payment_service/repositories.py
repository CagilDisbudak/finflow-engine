"""Data access (repository pattern). Repositories never commit – the caller owns the transaction.

Veri erişimi (repository deseni). Depolar commit etmez – işlemin sahibi çağırandır.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import String, case, cast, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from sqlalchemy.sql import Select

from finflow_common.events.schemas import PaymentStatus
from payment_service.domain.state_machine import PENDING_STATUSES
from payment_service.models import AccountDirectoryEntry, IdempotencyKey, Payment, PaymentStatusHistory

ORDERING_FIELDS: dict[str, Any] = {
    "created_at": Payment.created_at,
    "updated_at": Payment.updated_at,
    "completed_at": Payment.completed_at,
    "scheduled_for": Payment.scheduled_for,
    "amount": Payment.amount,
    "status": Payment.status,
    "payment_type": Payment.payment_type,
}


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@dataclass
class PaymentListCriteria:
    """Filters for ``GET /payments``. ``customer_id`` set ⇒ customer scope (initiated or own accounts)."""

    customer_id: uuid.UUID | None = None
    statuses: Sequence[str] = field(default_factory=tuple)
    payment_type: str | None = None
    account_id: uuid.UUID | None = None
    initiator_id: uuid.UUID | None = None
    date_from: datetime | None = None
    date_to: datetime | None = None
    search: str | None = None
    ordering: str = "-created_at"


class PaymentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # ------------------------------------------------------------------ single rows
    def get(self, payment_id: uuid.UUID, *, lock: bool = False) -> Payment | None:
        """Load a payment; ``lock=True`` takes ``SELECT … FOR UPDATE`` (serialises money mutations).

        ``lock=True`` satır kilidi alır (para değişikliklerini sıraya koyar).
        """
        stmt = select(Payment).where(Payment.id == payment_id).execution_options(populate_existing=True)
        if lock:
            stmt = stmt.with_for_update()
        return self.session.execute(stmt).scalar_one_or_none()

    def add(self, payment: Payment) -> Payment:
        self.session.add(payment)
        self.session.flush()
        return payment

    def add_history(self, *, payment_id: uuid.UUID, from_status: str | None, to_status: str, actor: str,
                    reason_code: str | None = None, reason: str | None = None, saga_step: str | None = None,
                    created_at: datetime | None = None) -> PaymentStatusHistory:
        row = PaymentStatusHistory(payment_id=payment_id, from_status=from_status, to_status=to_status,
                                   reason_code=reason_code, reason=reason, actor=actor, saga_step=saga_step)
        if created_at is not None:
            row.created_at = created_at
        self.session.add(row)
        return row

    def history(self, payment_id: uuid.UUID) -> list[PaymentStatusHistory]:
        stmt = (select(PaymentStatusHistory).where(PaymentStatusHistory.payment_id == payment_id)
                .order_by(PaymentStatusHistory.id))
        return list(self.session.execute(stmt).scalars())

    # ------------------------------------------------------------------ queries
    def list(self, criteria: PaymentListCriteria, *, offset: int, limit: int) -> tuple[list[Payment], int]:
        conditions: list[Any] = []
        if criteria.customer_id is not None:
            owned = owned_account_ids(criteria.customer_id)
            conditions.append(or_(Payment.initiator_id == criteria.customer_id,
                                  Payment.source_account_id.in_(owned),
                                  Payment.destination_account_id.in_(owned)))
        if criteria.statuses:
            conditions.append(Payment.status.in_(list(criteria.statuses)))
        if criteria.payment_type:
            conditions.append(Payment.payment_type == criteria.payment_type)
        if criteria.account_id is not None:
            conditions.append(or_(Payment.source_account_id == criteria.account_id,
                                  Payment.destination_account_id == criteria.account_id))
        if criteria.initiator_id is not None:
            conditions.append(Payment.initiator_id == criteria.initiator_id)
        if criteria.date_from is not None:
            conditions.append(Payment.created_at >= criteria.date_from)
        if criteria.date_to is not None:
            conditions.append(Payment.created_at < criteria.date_to)
        if criteria.search:
            term = _escape_like(criteria.search.strip())
            conditions.append(or_(cast(Payment.id, String).ilike(f"{term}%", escape="\\"),
                                  Payment.description.ilike(f"%{term}%", escape="\\")))

        total = self.session.execute(select(func.count(Payment.id)).where(*conditions)).scalar_one()
        descending = criteria.ordering.startswith("-")
        column = ORDERING_FIELDS[criteria.ordering.lstrip("-")]
        order = [column.desc().nulls_last() if descending else column.asc().nulls_last(),
                 Payment.id.desc() if descending else Payment.id.asc()]
        stmt = select(Payment).where(*conditions).order_by(*order).offset(offset).limit(limit)
        return list(self.session.execute(stmt).scalars()), int(total)

    def lock_due_scheduled(self, limit: int) -> list[Payment]:
        """Due scheduled payments, ``FOR UPDATE SKIP LOCKED`` so several beat workers never collide.

        Vadesi gelen zamanlanmış ödemeler; ``SKIP LOCKED`` sayesinde birden çok işçi çakışmaz.
        """
        stmt = (
            select(Payment)
            .where(Payment.status == PaymentStatus.CREATED.value, Payment.dispatched_at.is_(None),
                   Payment.scheduled_for.is_not(None), Payment.scheduled_for <= func.now())
            .order_by(Payment.scheduled_for, Payment.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list(self.session.execute(stmt).scalars())

    def pending(self, older_than_seconds: int, limit: int) -> list[Payment]:
        """Non-terminal payments whose processing started more than N seconds ago.

        Age reference: ``updated_at`` for REVERSING (the reversal started then), otherwise
        ``COALESCE(dispatched_at, created_at)``; scheduled payments that are not dispatched yet are excluded.
        """
        reference = case(
            (Payment.status == PaymentStatus.REVERSING.value, Payment.updated_at),
            else_=func.coalesce(Payment.dispatched_at, Payment.created_at),
        )
        stmt = (
            select(Payment)
            .where(Payment.status.in_([s.value for s in PENDING_STATUSES]),
                   or_(Payment.status != PaymentStatus.CREATED.value, Payment.dispatched_at.is_not(None)),
                   reference <= func.now() - timedelta(seconds=older_than_seconds))
            .order_by(reference, Payment.id)
            .limit(limit)
        )
        return list(self.session.execute(stmt).scalars())

    def completed_since(self, since: datetime | None, limit: int) -> list[Payment]:
        stmt = select(Payment).where(Payment.completed_at.is_not(None))
        if since is not None:
            stmt = stmt.where(Payment.completed_at >= since)
        stmt = stmt.order_by(Payment.completed_at, Payment.id).limit(limit)
        return list(self.session.execute(stmt).scalars())


def owned_account_ids(customer_id: uuid.UUID) -> Select[tuple[uuid.UUID]]:
    """Sub-select of the customer's account ids (from the projection). / Müşterinin hesap kimlikleri."""
    return select(AccountDirectoryEntry.account_id).where(AccountDirectoryEntry.customer_id == customer_id)


@dataclass(frozen=True)
class IdempotencyRecord:
    request_fingerprint: str
    response_status: int | None
    response_body: dict[str, Any] | None
    resource_id: uuid.UUID | None
    expires_at: datetime
    expired: bool


class IdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def insert_if_absent(self, client_id: uuid.UUID, operation: str, key: str, fingerprint: str,
                         ttl: timedelta) -> datetime | None:
        """``INSERT … ON CONFLICT DO NOTHING``; returns ``expires_at`` when this request inserted the row.

        If another uncommitted transaction holds the same key, PostgreSQL blocks this statement until that
        transaction ends (then it either conflicts or inserts). / Eşzamanlı işlem bitene kadar bekler.
        """
        stmt = (
            pg_insert(IdempotencyKey)
            .values(client_id=client_id, operation=operation, key=key, request_fingerprint=fingerprint,
                    expires_at=func.now() + ttl)
            .on_conflict_do_nothing(constraint="uq_idempotency_client_operation_key")
            .returning(IdempotencyKey.expires_at)
        )
        row = self.session.execute(stmt).first()
        return row[0] if row is not None else None

    def lock(self, client_id: uuid.UUID, operation: str, key: str) -> IdempotencyRecord | None:
        """``SELECT … FOR UPDATE`` the stored request. / Saklanan isteği kilitleyerek okur."""
        stmt = (
            select(IdempotencyKey.request_fingerprint, IdempotencyKey.response_status, IdempotencyKey.response_body,
                   IdempotencyKey.resource_id, IdempotencyKey.expires_at,
                   (IdempotencyKey.expires_at <= func.now()).label("expired"))
            .where(IdempotencyKey.client_id == client_id, IdempotencyKey.operation == operation,
                   IdempotencyKey.key == key)
            .with_for_update()
        )
        row = self.session.execute(stmt).first()
        if row is None:
            return None
        return IdempotencyRecord(row.request_fingerprint, row.response_status, row.response_body, row.resource_id,
                                 row.expires_at, bool(row.expired))

    def restart(self, client_id: uuid.UUID, operation: str, key: str, fingerprint: str,
                ttl: timedelta) -> datetime:
        """Re-arm an expired (not yet purged) key for a new request. / Süresi dolmuş anahtarı yeniden kullanır."""
        stmt = (
            update(IdempotencyKey)
            .where(IdempotencyKey.client_id == client_id, IdempotencyKey.operation == operation,
                   IdempotencyKey.key == key)
            .values(request_fingerprint=fingerprint, response_status=None, response_body=None, resource_id=None,
                    created_at=func.now(), expires_at=func.now() + ttl)
            .returning(IdempotencyKey.expires_at)
        )
        return self.session.execute(stmt).scalar_one()

    def complete(self, client_id: uuid.UUID, operation: str, key: str, *, status: int, body: dict[str, Any],
                 resource_id: uuid.UUID | None) -> None:
        stmt = (
            update(IdempotencyKey)
            .where(IdempotencyKey.client_id == client_id, IdempotencyKey.operation == operation,
                   IdempotencyKey.key == key)
            .values(response_status=status, response_body=body, resource_id=resource_id)
        )
        self.session.execute(stmt)

    def purge_expired(self, batch_size: int) -> int:
        """Delete one batch of expired keys. / Süresi dolmuş anahtarlardan bir grubu siler."""
        expired_ids = (select(IdempotencyKey.id).where(IdempotencyKey.expires_at < func.now())
                       .order_by(IdempotencyKey.id).limit(batch_size).scalar_subquery())
        result = self.session.execute(delete(IdempotencyKey).where(IdempotencyKey.id.in_(expired_ids)))
        return int(result.rowcount or 0)  # type: ignore[attr-defined]


class AccountDirectoryRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, account_id: uuid.UUID) -> AccountDirectoryEntry | None:
        return self.session.get(AccountDirectoryEntry, account_id)

    def get_by_number(self, account_number: str) -> AccountDirectoryEntry | None:
        stmt = select(AccountDirectoryEntry).where(AccountDirectoryEntry.account_number == account_number)
        return self.session.execute(stmt).scalar_one_or_none()

    def upsert_created(self, *, account_id: uuid.UUID, customer_id: uuid.UUID, account_number: str, currency: str,
                       account_type: str, status: str, created_at: datetime) -> None:
        """Apply ``account.created``; immutable fields are refreshed, status only if not older.

        ``account.created`` olayını uygular; durum yalnızca daha yeni ise güncellenir.
        """
        table = AccountDirectoryEntry.__table__
        stmt = pg_insert(table).values(account_id=account_id, customer_id=customer_id, account_number=account_number,
                                       currency=currency, account_type=account_type, status=status,
                                       status_changed_at=created_at, source="EVENT")
        newer = or_(table.c.status_changed_at.is_(None), table.c.status_changed_at <= stmt.excluded.status_changed_at)
        stmt = stmt.on_conflict_do_update(
            index_elements=[table.c.account_id],
            set_={
                "customer_id": stmt.excluded.customer_id,
                "account_number": stmt.excluded.account_number,
                "currency": stmt.excluded.currency,
                "account_type": stmt.excluded.account_type,
                "status": case((newer, stmt.excluded.status), else_=table.c.status),
                "status_changed_at": case((newer, stmt.excluded.status_changed_at), else_=table.c.status_changed_at),
                "source": "EVENT",
                "updated_at": func.now(),
            },
        )
        self.session.execute(stmt)

    def apply_status_change(self, account_id: uuid.UUID, to_status: str, changed_at: datetime) -> bool | None:
        """Apply ``account.status_changed``. ``None`` = account unknown yet, ``False`` = stale event ignored.

        ``None`` = hesap henüz bilinmiyor, ``False`` = eski olay yok sayıldı.
        """
        row = self.session.get(AccountDirectoryEntry, account_id, with_for_update=True)
        if row is None:
            return None
        if row.status_changed_at is not None and row.status_changed_at > changed_at:
            return False
        row.status = to_status
        row.status_changed_at = changed_at
        row.updated_at = func.now()
        return True

    def cache_from_api(self, *, account_id: uuid.UUID, customer_id: uuid.UUID, account_number: str, currency: str,
                       account_type: str, status: str) -> None:
        """Read-through cache of an Account Service lookup (never overwrites event-sourced rows).

        Hesap servisi sorgusunun önbelleği (olaylardan gelen kayıtların üzerine yazmaz).
        """
        stmt = (
            pg_insert(AccountDirectoryEntry.__table__)
            .values(account_id=account_id, customer_id=customer_id, account_number=account_number, currency=currency,
                    account_type=account_type, status=status, status_changed_at=func.now(), source="API")
            .on_conflict_do_nothing()
        )
        self.session.execute(stmt)
