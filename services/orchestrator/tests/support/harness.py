"""In-process end-to-end harness: real orchestrator code + real PostgreSQL + simulated participants.

Süreç içi uçtan uca test düzeneği: gerçek orkestratör kodu + gerçek PostgreSQL + simüle katılımcılar.

Message path / Mesaj yolu::

    participant reply ──► MessageProcessor (finflow_common) ──► consumers.handle ──► SagaService (DB tx)
          ▲                                                                                │ outbox rows
          └──── World.route ◄── InMemoryProducer ◄── OutboxRelay (finflow_common) ◄────────┘

Time is a fake clock shared by the saga service and the recovery loop, so timeouts are exercised without
sleeping. / Zaman, saga servisi ve kurtarma döngüsünün paylaştığı sahte bir saattir.
"""

from __future__ import annotations

import random
import uuid
from collections import deque
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from finflow_common.events.catalog import topic_for
from finflow_common.events.envelope import EventEnvelope
from finflow_common.events.schemas import SagaStatus, SagaType
from finflow_common.messaging.consumer import MessageProcessor, Outcome
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.sqlalchemy import OutboxRelay
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from orchestrator_service.config import OrchestratorSettings
from orchestrator_service.consumers import CONSUMER, build_handlers
from orchestrator_service.db import messaging
from orchestrator_service.domain.model import TIMED_STATUSES
from orchestrator_service.models import Saga
from orchestrator_service.services.recovery import RecoveryService
from orchestrator_service.services.saga_service import SagaService
from tests.support.participants import World


class FakeClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_settings(**overrides: object) -> OrchestratorSettings:
    values: dict[str, object] = {"saga_step_timeout_seconds": 15.0, "saga_max_attempts": 8,
                                 "saga_retry_cap_seconds": 120.0, "recovery_batch_size": 500}
    values.update(overrides)
    return OrchestratorSettings(**values)  # type: ignore[arg-type]


test_settings.__test__ = False  # type: ignore[attr-defined]  # not a pytest test


class DbSagaHarness:
    def __init__(self, session_factory: sessionmaker[Session], world: World | None = None, *,
                 settings: OrchestratorSettings | None = None, seed: int = 7) -> None:
        self.session_factory = session_factory
        self.world = world or World()
        self.settings = settings or test_settings()
        self.clock = FakeClock()
        self.service = SagaService(self.settings, clock=self.clock, rng=random.Random(seed))
        self.retry_producer = InMemoryProducer()
        self.processor = MessageProcessor(service=CONSUMER, group_id=CONSUMER,
                                          handlers=build_handlers(self.service, session_factory),
                                          producer=self.retry_producer, max_retries=5)
        self.relay_producer = InMemoryProducer()
        self.relay = OutboxRelay(session_factory, messaging, self.relay_producer)
        self.recovery = RecoveryService(self.service, session_factory, clock=self.clock)
        self.inbound: deque[EventEnvelope] = deque()
        self.cursor = 0
        self.consumed = 0
        self.outcomes: list[Outcome] = []
        self.hooks: list[tuple[int, Callable[[], list[EventEnvelope]]]] = []

    # ------------------------------------------------------------------------- inputs
    def send(self, *envelopes: EventEnvelope) -> None:
        self.inbound.extend(envelopes)

    def after(self, consumed: int, make: Callable[[], list[EventEnvelope]]) -> None:
        """Inject messages once the orchestrator has consumed ``consumed`` messages (e.g. a cancellation)."""
        self.hooks.append((consumed, make))

    def consume(self, env: EventEnvelope) -> Outcome:
        outcome = self.processor.process(topic_for(env.event_type), env.key, env.to_bytes(), env.kafka_headers())
        self.outcomes.append(outcome)
        self.consumed += 1
        for hook in [h for h in self.hooks if h[0] <= self.consumed]:
            self.hooks.remove(hook)
            self.inbound.extend(hook[1]())
        return outcome

    def publish_outbox(self) -> list[EventEnvelope]:
        while self.relay.run_once():
            pass
        new = self.relay_producer.messages[self.cursor:]
        self.cursor = len(self.relay_producer.messages)
        return [EventEnvelope.from_bytes(m.value) for m in new]

    # --------------------------------------------------------------------------- loop
    def run(self, *, max_rounds: int = 2000, allow_timeouts: bool = True) -> int:
        """Pump messages until quiescent; advance the fake clock to fire timeouts when idle."""
        for rounds in range(max_rounds):
            progressed = False
            while self.inbound:
                self.consume(self.inbound.popleft())
                progressed = True
            for env in self.publish_outbox():
                self.inbound.extend(self.world.route(env))
                progressed = True
            if progressed:
                continue
            reviews = self.world.due_reviews()
            if reviews:
                self.inbound.extend(reviews)
                continue
            if self.hooks:
                _, make = self.hooks.pop(0)
                self.inbound.extend(make())
                continue
            due = self.next_due()
            if allow_timeouts and due is not None:
                if due > self.clock.now:
                    self.clock.now = due + timedelta(seconds=1)
                self.recovery.run_once()
                continue
            return rounds
        raise AssertionError("harness did not converge")

    def next_due(self) -> datetime | None:
        with self.session_factory() as s:
            return s.scalar(select(func.min(Saga.next_retry_at))
                            .where(Saga.status.in_([x.value for x in TIMED_STATUSES])))

    # ------------------------------------------------------------------------ queries
    def saga(self, payment_id: uuid.UUID, saga_type: SagaType | None = None) -> Saga:
        with self.session_factory() as s:
            stmt = select(Saga).where(Saga.payment_id == payment_id)
            if saga_type is not None:
                stmt = stmt.where(Saga.saga_type == saga_type.value)
            else:
                stmt = stmt.where(Saga.saga_type != SagaType.REVERSAL.value)
            row = s.scalars(stmt).one()
            _ = row.steps  # load while the session is open
            return row

    def statuses(self) -> dict[str, int]:
        with self.session_factory() as s:
            rows = s.execute(select(Saga.status, func.count()).group_by(Saga.status)).all()
            return {k: int(v) for k, v in rows}

    def all_terminal(self) -> bool:
        st = self.statuses()
        return all(k in {SagaStatus.COMPLETED, SagaStatus.FAILED, SagaStatus.CANCELLED} for k in st)

    def assert_no_dead_letters(self) -> None:
        assert Outcome.DEAD_LETTERED not in self.outcomes
        assert not self.retry_producer.messages, [m.topic for m in self.retry_producer.messages]
