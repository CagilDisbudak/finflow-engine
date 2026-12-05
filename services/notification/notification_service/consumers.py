"""Kafka handlers of the notification service. / Bildirim servisinin Kafka işleyicileri.

``notification.requested`` → render + store per channel + ``notification.sent`` (one transaction).
Failure simulation: ``chaos:notification:fail_processing`` (or ``unavailable``) raises ``RetryableError``
so the message flows to ``retry.notification-service`` and finally the DLQ; payments are unaffected.
Hata simülasyonu: mesaj retry topic'ine, ardından DLQ'ya gider; ödemeler etkilenmez.
"""

from __future__ import annotations

from collections.abc import Callable

from pydantic import ValidationError
from sqlalchemy.orm import Session, sessionmaker

from finflow_common.chaos import Chaos
from finflow_common.events import EventEnvelope
from finflow_common.events.schemas import NotificationRequested
from finflow_common.logging import get_logger
from finflow_common.messaging.consumer import MessageContext
from finflow_common.messaging.errors import NonRetryableError, RetryableError
from finflow_common.outbox.sqlalchemy import Messaging
from notification_service import SERVICE_NAME
from notification_service.domain.templates import UnknownTemplateError
from notification_service.services import notifications as service

log = get_logger(__name__)

CONSUMER = SERVICE_NAME
TOPICS = ["notification.requested"]


class NotificationConsumers:
    """Handler set with injectable session factory and chaos. / Enjekte edilebilir oturum ve chaos ile işleyiciler."""

    def __init__(
        self, session_factory: sessionmaker[Session], messaging: Messaging, chaos: Chaos | None = None
    ) -> None:
        self.session_factory = session_factory
        self.messaging = messaging
        self.chaos = chaos

    def handlers(self) -> dict[str, Callable[[EventEnvelope, MessageContext], None]]:
        return {"notification.requested": self.handle_notification_requested}

    def handle_notification_requested(self, env: EventEnvelope, ctx: MessageContext | None = None) -> None:
        if self.chaos is not None and (self.chaos.active("fail_processing") or self.chaos.active("unavailable")):
            # Checked before claiming so a retried message is processed normally once the fault clears.
            # Inbox kaydından önce kontrol edilir; hata kalkınca yeniden deneme normal işlenir.
            raise RetryableError("notification processing failed (simulated outage)")
        try:
            cmd = NotificationRequested.model_validate(env.payload)
        except ValidationError as exc:
            raise NonRetryableError(f"invalid notification.requested payload: {exc}") from exc
        try:
            with self.session_factory.begin() as session:
                if not self.messaging.claim(session, CONSUMER, env):
                    return
                stored = service.process_request(session, self.messaging, env, cmd)
        except UnknownTemplateError as exc:
            raise NonRetryableError(str(exc)) from exc
        log.info("notification_processed", event_id=str(env.event_id), template=cmd.template,
                 channels=[s.channel for s in stored])
