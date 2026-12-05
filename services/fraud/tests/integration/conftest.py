"""Integration fixtures (real PostgreSQL). / Entegrasyon fikstürleri (gerçek PostgreSQL)."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from finflow_common.events import EventEnvelope
from fraud_service.consumers import FraudConsumers
from fraud_service.db import SessionLocal, messaging
from tests.helpers import FixedModel


@pytest.fixture()
def model() -> FixedModel:
    return FixedModel(0.0)


@pytest.fixture()
def consumers(db, model) -> FraudConsumers:
    return FraudConsumers(SessionLocal, chaos=None, model_provider=lambda: model)


@pytest.fixture()
def handlers(consumers) -> dict:
    return consumers.handlers()


def outbox(event_type: str | None = None) -> list[EventEnvelope]:
    model = messaging.OutboxMessage
    with SessionLocal() as session:
        stmt = select(model).order_by(model.id)
        if event_type:
            stmt = stmt.where(model.event_type == event_type)
        return [EventEnvelope.model_validate(row.payload) for row in session.execute(stmt).scalars()]
