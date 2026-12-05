"""Notification application service: render, store per channel, write ``notification.sent`` to the outbox.

Bildirim uygulama servisi: şablonu işler, kanal başına saklar, ``notification.sent`` olayını outbox'a yazar.

* IN_APP → stored, status ``DELIVERED`` (visible via the API). / Uygulama içi: saklanır.
* EMAIL → **simulated**: logged with a masked address, status ``SENT``. / E-posta: simüle edilir, maskeli loglanır.
* Idempotent: ``UNIQUE(event_id, channel)`` + inbox claim in the same transaction.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from finflow_common.events import EventEnvelope, new_event
from finflow_common.events.schemas import NotificationRequested, NotificationSent
from finflow_common.logging import get_logger
from finflow_common.masking import mask_email, mask_mapping
from finflow_common.outbox.sqlalchemy import Messaging
from notification_service import SERVICE_NAME
from notification_service import repositories as repo
from notification_service.domain.templates import render
from notification_service.models import (
    CHANNEL_EMAIL,
    CHANNEL_IN_APP,
    STATUS_DELIVERED,
    STATUS_SENT,
    SUPPORTED_CHANNELS,
    Notification,
)

log = get_logger(__name__)


@dataclass(frozen=True)
class StoredNotification:
    notification_id: uuid.UUID
    channel: str


def normalize_channels(channels: list[str]) -> list[str]:
    """Upper-case, de-duplicate (order kept) and drop unsupported channels. / Kanalları normalleştirir."""
    result: list[str] = []
    for raw in channels:
        channel = str(raw).strip().upper()
        if channel not in SUPPORTED_CHANNELS:
            log.warning("notification_channel_unsupported", channel=channel)
            continue
        if channel not in result:
            result.append(channel)
    return result


def email_address_for(cmd: NotificationRequested) -> str:
    """Recipient address of the simulated e-mail. / Simüle e-postanın alıcı adresi.

    Events carry no e-mail address, so a synthetic one is derived unless ``params.email`` is provided.
    Olaylar e-posta adresi taşımadığından ``params.email`` yoksa sentetik bir adres üretilir.
    """
    email = cmd.params.get("email")
    if isinstance(email, str) and "@" in email:
        return email.strip()
    return f"customer-{str(cmd.customer_id)[:8]}@finflow.invalid"


def process_request(
    session: Session, messaging: Messaging, envelope: EventEnvelope, cmd: NotificationRequested
) -> list[StoredNotification]:
    """Store one notification per channel and stage ``notification.sent`` events (caller owns the transaction).

    Kanal başına bir bildirim saklar ve ``notification.sent`` olaylarını hazırlar (işlem çağırana aittir).
    Raises ``UnknownTemplateError`` for unknown templates (→ DLQ).
    """
    rendered = render(cmd.template, cmd.params)
    now = datetime.now(UTC)
    safe_params = mask_mapping(dict(cmd.params))
    stored: list[StoredNotification] = []
    for channel in normalize_channels(cmd.channels):
        recipient: str | None = None
        status = STATUS_DELIVERED
        if channel == CHANNEL_EMAIL:
            recipient = mask_email(email_address_for(cmd))
            status = STATUS_SENT
        notification_id = uuid.uuid4()
        inserted = repo.insert_if_absent(
            session,
            {
                "id": notification_id,
                "event_id": envelope.event_id,
                "channel": channel,
                "customer_id": cmd.customer_id,
                "template": rendered.template,
                "payment_id": cmd.payment_id,
                "subject": rendered.subject,
                "body": rendered.body,
                "subject_tr": rendered.subject_tr,
                "body_tr": rendered.body_tr,
                "status": status,
                "recipient": recipient,
                "params": safe_params,
                "sent_at": now,
            },
        )
        if inserted is None:
            log.info("notification_duplicate_skipped", event_id=str(envelope.event_id), channel=channel)
            continue
        if channel == CHANNEL_EMAIL:
            # Simulated delivery: nothing leaves the system. / Simüle teslimat: sistem dışına hiçbir şey çıkmaz.
            log.info("email_simulated", to=recipient, subject=rendered.subject, template=rendered.template,
                     notification_id=str(inserted))
        messaging.add(
            session,
            new_event(
                "notification.sent",
                NotificationSent(
                    notification_id=inserted,
                    customer_id=cmd.customer_id,
                    channel=channel,
                    template=rendered.template,
                    payment_id=cmd.payment_id,
                    sent_at=now,
                ),
                producer=SERVICE_NAME,
                key=str(cmd.customer_id),
                correlation_id=envelope.correlation_id,
                causation_id=envelope.event_id,
            ),
        )
        stored.append(StoredNotification(inserted, channel))
    return stored


def list_notifications(
    session: Session, customer_id: uuid.UUID, *, channel: str | None, unread: bool | None, offset: int, limit: int
) -> tuple[list[Notification], int]:
    items, total = repo.list_owned(session, customer_id, channel=channel, unread=unread, offset=offset, limit=limit)
    return list(items), total


def mark_read(session: Session, notification_id: uuid.UUID, customer_id: uuid.UUID) -> Notification | None:
    """Mark an own notification as read (idempotent); ``None`` if not found/not owned.

    Kendi bildirimini okundu olarak işaretler (idempotent); bulunamazsa ``None``.
    """
    notification = repo.get_owned(session, notification_id, customer_id, for_update=True)
    if notification is None:
        return None
    if notification.read_at is None:
        repo.mark_read(session, notification_id, datetime.now(UTC))
        session.refresh(notification)
    return notification


def unread_count(session: Session, customer_id: uuid.UUID) -> int:
    return repo.unread_count(session, customer_id)


__all__ = [
    "CHANNEL_EMAIL",
    "CHANNEL_IN_APP",
    "StoredNotification",
    "email_address_for",
    "list_notifications",
    "mark_read",
    "normalize_channels",
    "process_request",
    "unread_count",
]
