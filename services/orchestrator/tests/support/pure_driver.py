"""Database-free saga driver: feeds the pure engine with simulated participant replies.

Veritabanı gerektirmeyen saga sürücüsü: saf motoru simüle katılımcı yanıtlarıyla besler.

It mirrors the application semantics (inbox de-duplication, saga lookup, accepted/ignored decisions,
timeouts) in memory so property tests can explore thousands of interleavings quickly.
Uygulama anlamını bellekte taklit eder; özellik testleri binlerce senaryoyu hızla dener.
"""

from __future__ import annotations

import uuid
from collections import deque
from datetime import UTC, datetime, timedelta

from finflow_common.events.envelope import EventEnvelope, new_event
from finflow_common.events.schemas import PaymentRequested, PaymentReversalRequested, SagaType

from orchestrator_service.domain import engine
from orchestrator_service.domain.model import (
    TIMED_STATUSES,
    Decision,
    IncomingEvent,
    SagaState,
    StepLogEntry,
    saga_type_for,
)
from tests.support.participants import World


class PureSagaDriver:
    def __init__(self, world: World, *, max_attempts: int = 8) -> None:
        self.world = world
        self.max_attempts = max_attempts
        self.now = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)
        self.states: dict[uuid.UUID, SagaState] = {}
        self.index: dict[tuple[uuid.UUID, SagaType], uuid.UUID] = {}
        self.logs: dict[uuid.UUID, list[StepLogEntry]] = {}
        self.inbox: set[uuid.UUID] = set()
        self.inbound: deque[EventEnvelope] = deque()
        self.outbox: deque[EventEnvelope] = deque()
        self.consumed = 0
        self.injections: list[tuple[int, EventEnvelope]] = []

    def send(self, *envelopes: EventEnvelope) -> None:
        self.inbound.extend(envelopes)

    def inject_after(self, consumed: int, env: EventEnvelope) -> None:
        self.injections.append((consumed, env))

    # ------------------------------------------------------------------------------ apply
    def _apply(self, saga_id: uuid.UUID, decision: Decision) -> None:
        if decision.accepted:
            self.states[saga_id] = decision.new_state
        self.logs.setdefault(saga_id, []).extend(decision.step_log)
        for emit in decision.commands_to_emit:
            self.outbox.append(new_event(emit.event_type, dict(emit.payload), producer="orchestrator-service",
                                         key=emit.key))

    def _locate(self, env: EventEnvelope) -> SagaState | None:
        payload = env.payload
        pid = uuid.UUID(payload["payment_id"]) if payload.get("payment_id") else None
        if env.event_type in ("payment.cancellation_requested", "fraud.reviewed") and pid is not None:
            for st in (SagaType.TRANSFER, SagaType.WITHDRAWAL, SagaType.DEPOSIT):
                if (pid, st) in self.index and (env.event_type != "fraud.reviewed" or not payload.get("saga_id")):
                    return self.states[self.index[(pid, st)]]
        if payload.get("saga_id"):
            return self.states.get(uuid.UUID(payload["saga_id"]))
        return None

    def consume(self, env: EventEnvelope) -> None:
        self.consumed += 1
        for item in [i for i in self.injections if i[0] <= self.consumed]:
            self.injections.remove(item)
            self.inbound.append(item[1])
        if env.event_id in self.inbox:
            return
        self.inbox.add(env.event_id)
        incoming = IncomingEvent(env.event_type, env.payload, env.event_id, env.occurred_at, env.causation_id)
        if env.event_type == "payment.requested":
            req = PaymentRequested.model_validate(env.payload)
            key = (req.payment_id, saga_type_for(req.payment_type))
            if key in self.index:
                self._apply(self.index[key], engine.on_duplicate_request(self.states[self.index[key]], incoming,
                                                                         now=self.now))
                return
            decision = engine.start_payment_saga(req, saga_id=uuid.uuid4(), now=self.now, event_id=env.event_id)
            self.index[key] = decision.new_state.saga_id
            self._apply(decision.new_state.saga_id, decision)
            return
        if env.event_type == "payment.reversal_requested":
            rev = PaymentReversalRequested.model_validate(env.payload)
            key = (rev.payment_id, SagaType.REVERSAL)
            if key in self.index:
                self._apply(self.index[key], engine.on_duplicate_request(self.states[self.index[key]], incoming,
                                                                         now=self.now))
                return
            fwd = next((self.states[self.index[(rev.payment_id, t)]] for t in
                        (SagaType.TRANSFER, SagaType.WITHDRAWAL, SagaType.DEPOSIT)
                        if (rev.payment_id, t) in self.index), None)
            decision = engine.start_reversal_saga(
                rev, saga_id=uuid.uuid4(), now=self.now, event_id=env.event_id,
                source_customer_id=fwd.context.source_customer_id if fwd else None,
                destination_customer_id=fwd.context.destination_customer_id if fwd else None)
            self.index[key] = decision.new_state.saga_id
            self._apply(decision.new_state.saga_id, decision)
            return
        state = self._locate(env)
        if state is None:
            return
        self._apply(state.saga_id, engine.advance(state, incoming, now=self.now))

    # ------------------------------------------------------------------------------- loop
    def run(self, *, max_rounds: int = 5000) -> None:
        for _ in range(max_rounds):
            if self.inbound:
                self.consume(self.inbound.popleft())
                continue
            if self.outbox:
                self.inbound.extend(self.world.route(self.outbox.popleft()))
                continue
            reviews = self.world.due_reviews()
            if reviews:
                self.inbound.extend(reviews)
                continue
            if self.injections:
                self.inbound.append(self.injections.pop(0)[1])
                continue
            timed = [s for s in self.states.values() if s.status in TIMED_STATUSES]
            if not timed:
                return
            self.now += timedelta(seconds=150)
            for state in timed:
                self._apply(state.saga_id, engine.on_timeout(state, max_attempts=self.max_attempts, now=self.now))
        raise AssertionError("pure driver did not converge")

    def state_of(self, payment_id: uuid.UUID, saga_type: SagaType) -> SagaState:
        return self.states[self.index[(payment_id, saga_type)]]
