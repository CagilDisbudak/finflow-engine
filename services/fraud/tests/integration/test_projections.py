"""Behavioural projections from events (inbox-deduplicated). / Olaylardan davranış projeksiyonları."""

from __future__ import annotations

import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from finflow_common.events import EventEnvelope
from finflow_common.messaging import NonRetryableError
from fraud_service import repositories as repo
from fraud_service.db import SessionLocal
from fraud_service.domain.inputs import PaymentFacts
from fraud_service.domain.thresholds import FraudThresholds
from fraud_service.models import AccountProfile, CustomerProfile, KnownBeneficiary, PaymentObservation
from tests.helpers import (
    NOW,
    add_history,
    build_world,
    ctx,
    customer_registered,
    payment_requested,
    status_changed,
)


def test_customer_and_account_projection_and_duplicate_delivery(handlers):
    world = build_world(handlers, customer_age_days=3, source_age_days=2)
    dup = customer_registered(world.customer, NOW - timedelta(days=3))
    handlers["customer.registered"](dup, ctx())
    handlers["customer.registered"](dup, ctx())  # re-delivery → inbox skips it
    with SessionLocal() as s:
        assert s.get(CustomerProfile, world.customer).registered_at == NOW - timedelta(days=3)
        src = s.get(AccountProfile, world.source)
        assert src.customer_id == world.customer and src.currency == "USD"
        assert s.execute(select(func.count()).select_from(CustomerProfile)).scalar_one() == 1


def test_payment_observation_lifecycle_and_known_beneficiary(handlers):
    world = build_world(handlers)
    [pid] = add_history(handlers, world, count=1, amount="120.50", start=NOW - timedelta(days=1),
                        step=timedelta(hours=1))
    with SessionLocal() as s:
        obs = s.get(PaymentObservation, pid)
        assert obs.amount == Decimal("120.5000") and obs.customer_id == world.customer
        assert obs.status == "COMPLETED" and obs.final_status == "COMPLETED" and obs.completed_at is not None
        kb = s.execute(select(KnownBeneficiary)).scalar_one()
        assert (kb.source_account_id, kb.destination_account_id, kb.completed_count) == (
            world.source, world.destination, 1)
        assert repo.is_known_beneficiary(s, world.source, world.destination)
        assert not repo.is_known_beneficiary(s, world.destination, world.source)


def test_repeated_completion_does_not_double_count(handlers):
    world = build_world(handlers)
    [pid] = add_history(handlers, world, count=1, amount="10.00", start=NOW - timedelta(hours=3),
                        step=timedelta(hours=1))
    again = status_changed(pid, "COMPLETED", initiator=world.customer, source=world.source,
                           destination=world.destination, amount="10.00", at=NOW - timedelta(hours=2))
    handlers["payment.status_changed"](again, ctx())  # different event id, same fact
    add_history(handlers, world, count=1, amount="11.00", start=NOW - timedelta(hours=1), step=timedelta(hours=1))
    with SessionLocal() as s:
        assert s.execute(select(KnownBeneficiary.completed_count)).scalar_one() == 2


def test_status_change_before_payment_requested_is_tolerated(handlers):
    world = build_world(handlers)
    pid = uuid.uuid4()
    handlers["payment.status_changed"](status_changed(pid, "FAILED", initiator=world.customer, source=world.source,
                                                      destination=world.destination, amount="50.00",
                                                      at=NOW, created_at=NOW - timedelta(minutes=1)), ctx())
    handlers["payment.requested"](payment_requested(pid, initiator=world.customer, source=world.source,
                                                    destination=world.destination, amount="50.00",
                                                    at=NOW - timedelta(minutes=1)), ctx())
    with SessionLocal() as s:
        obs = s.get(PaymentObservation, pid)
        assert obs.final_status == "FAILED" and obs.failed_at == NOW
        assert obs.requested_at == NOW - timedelta(minutes=1)


def test_deposit_customer_resolved_from_destination_owner(handlers):
    world = build_world(handlers)
    operator, pid = uuid.uuid4(), uuid.uuid4()
    handlers["payment.requested"](payment_requested(pid, initiator=operator, source=None, destination=world.source,
                                                    amount="500.00", at=NOW, payment_type="DEPOSIT"), ctx())
    with SessionLocal() as s:
        assert s.get(PaymentObservation, pid).customer_id == world.customer


def test_behaviour_snapshot_from_projections(handlers):
    world = build_world(handlers, customer_age_days=10, source_age_days=5, destination_age_days=2)
    add_history(handlers, world, count=4, amount="100.00", start=NOW - timedelta(days=4), step=timedelta(days=1))
    add_history(handlers, world, count=3, amount="60.00", start=NOW - timedelta(minutes=12),
                step=timedelta(minutes=5), final_status="FAILED")
    add_history(handlers, world, count=1, amount="70.00", start=NOW - timedelta(days=2), step=timedelta(hours=1),
                final_status="CANCELLED")
    payment = PaymentFacts(payment_id=uuid.uuid4(), payment_type="TRANSFER", amount=Decimal("300.00"),
                           currency="USD", requested_at=NOW, customer_id=world.customer,
                           source_account_id=world.source, destination_account_id=world.destination)
    with SessionLocal() as s:
        b = repo.build_behaviour(s, payment, FraudThresholds())
    assert b.history_amounts == (Decimal("100.00"),) * 4  # FAILED / CANCELLED excluded from amounts
    assert len(b.history_hours) == 8 and b.failed_24h == 3
    assert (b.tx_count_1h, b.tx_count_window) == (3, 2)  # failed attempts still count as velocity
    assert b.account_age_days == pytest.approx(5) and b.customer_age_days == pytest.approx(10)
    assert b.destination_age_days == pytest.approx(2) and b.destination_owner_id == world.other_customer
    assert b.is_known_beneficiary is True and b.avg_daily_count == pytest.approx(5 / 4)


def test_invalid_payload_is_non_retryable(handlers):
    bad = EventEnvelope(event_type="customer.registered", correlation_id="corr-test-1", producer="x", key="k",
                        payload={"customer_id": "not-a-uuid"})  # bypasses producer-side validation
    with pytest.raises(NonRetryableError):
        handlers["customer.registered"](bad, ctx())


def test_settings_row_is_recreated_if_missing(db):
    from sqlalchemy import text

    with SessionLocal.begin() as s:
        s.execute(text("DELETE FROM fraud_settings"))
    with SessionLocal.begin() as s:
        assert repo.thresholds_from_row(repo.get_settings_row(s)) == FraudThresholds()
