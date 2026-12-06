"""Recovery loop: timeouts, re-sends and STUCK detection (runs in the worker).

Kurtarma döngüsü: zaman aşımları, yeniden gönderimler ve STUCK tespiti (worker içinde çalışır).

Every ``RECOVERY_INTERVAL_SECONDS`` (≈2 s) the loop picks RUNNING / COMPENSATING sagas whose
``next_retry_at`` has passed and, per saga in its own short transaction (``FOR UPDATE SKIP LOCKED``):
* re-sends the stored last command with an **identical payload and a new event_id** through the outbox,
  ``attempts += 1`` and ``next_retry_at = now + min(timeout · 2^attempts, cap) + jitter``;
* after ``SAGA_MAX_ATTEMPTS`` re-sends marks the saga ``STUCK`` (+ ``saga.state_changed``).
Because all state lives in PostgreSQL the loop resumes correctly after any restart.
Tüm durum PostgreSQL'de tutulduğu için döngü her yeniden başlatmadan sonra doğru şekilde devam eder.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from finflow_common.events.schemas import SagaStatus
from finflow_common.logging import get_logger
from finflow_common.metrics import SAGAS_ACTIVE
from sqlalchemy.orm import Session, sessionmaker

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import ACTIVE_STATUSES
from orchestrator_service.repositories import SagaRepository, to_state
from orchestrator_service.services.saga_service import Clock, SagaService

log = get_logger(__name__)


@dataclass
class RecoveryResult:
    resent: int = 0
    stuck: int = 0
    skipped: int = 0


class RecoveryService:
    def __init__(self, saga_service: SagaService, session_factory: sessionmaker[Session], *,
                 clock: Clock | None = None) -> None:
        self.saga_service = saga_service
        self.session_factory = session_factory
        self.settings = saga_service.settings
        self.clock = clock or saga_service.clock
        self._last_gauge = float("-inf")  # monotonic() counts from boot / açılıştan sayar

    def run_once(self) -> RecoveryResult:
        result = RecoveryResult()
        now = self.clock()
        with self.session_factory() as session:
            ids = SagaRepository(session).due_ids(now, self.settings.recovery_batch_size)
        for saga_id in ids:
            # One short transaction per saga: a poison saga can never block the others.
            # Saga başına kısa bir işlem: sorunlu bir saga diğerlerini engelleyemez.
            with self.session_factory.begin() as session:
                repo = SagaRepository(session)
                row = repo.lock_due(saga_id, now)
                if row is None:  # locked by another worker or already progressed / başka worker işliyor
                    result.skipped += 1
                    continue
                decision = engine.on_timeout(to_state(row), max_attempts=self.settings.saga_max_attempts, now=now)
                if not decision.accepted:
                    result.skipped += 1
                    continue
                self.saga_service.apply(session, row, decision, causation_id=row.last_command_id)
                if decision.new_state.status == SagaStatus.STUCK:
                    result.stuck += 1
                    log.warning("saga_stuck", saga_id=str(row.id), payment_id=str(row.payment_id),
                                step=row.current_step, attempts=row.attempts)
                else:
                    result.resent += 1
                    log.info("saga_command_resent", saga_id=str(row.id), step=row.current_step,
                             attempt=row.attempts, command=row.last_command_type)
        return result

    def refresh_gauges(self) -> dict[str, int]:
        with self.session_factory() as session:
            counts = SagaRepository(session).counts_by_status()
        for status in ACTIVE_STATUSES:
            SAGAS_ACTIVE.labels(status.value).set(counts.get(status.value, 0))
        return counts

    def run_forever(self, stop_event: threading.Event, interval: float | None = None) -> None:
        wait = interval if interval is not None else self.settings.recovery_interval_seconds
        log.info("saga_recovery_started", interval_s=wait, max_attempts=self.settings.saga_max_attempts)
        while not stop_event.is_set():
            try:
                self.run_once()
                if time.monotonic() - self._last_gauge >= self.settings.gauge_refresh_seconds:
                    self.refresh_gauges()
                    self._last_gauge = time.monotonic()
            except Exception as exc:  # noqa: BLE001 - keep the loop alive; the next tick retries
                log.error("saga_recovery_error", error=str(exc))
            stop_event.wait(wait)
        log.info("saga_recovery_stopped")
