"""``fraud.evaluate_payment`` consumer: levels, alerts, idempotency, chaos override (real PostgreSQL).

Değerlendirme tüketicisi: seviyeler, uyarılar, idempotency, chaos müdahalesi (gerçek PostgreSQL).
"""

from __future__ import annotations

import threading
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from finflow_common.chaos import Chaos
from finflow_common.events.schemas import FraudChecked
from finflow_common.messaging import RetryableError
from finflow_common.messaging.consumer import MessageProcessor, Outcome
from finflow_common.messaging.producer import InMemoryProducer
from fraud_service.consumers import FraudConsumers
from fraud_service.db import SessionLocal
from fraud_service.ml.model import get_default_model
from fraud_service.models import FraudAlert, FraudAssessment, ModelVersion
from tests.conftest import FakeRedis
from tests.helpers import NOW, FixedModel, add_history, build_world, ctx, evaluate_command, resend
from tests.integration.conftest import outbox


def _assessment(payment_id: uuid.UUID) -> FraudAssessment:
    with SessionLocal() as s:
        return s.execute(select(FraudAssessment).where(FraudAssessment.payment_id == payment_id)).scalar_one()


def _alert(payment_id: uuid.UUID) -> FraudAlert | None:
    with SessionLocal() as s:
        return s.execute(select(FraudAlert).where(FraudAlert.payment_id == payment_id)).scalar_one_or_none()


def _count(model) -> int:
    with SessionLocal() as s:
        return s.execute(select(func.count()).select_from(model)).scalar_one()


def _cmd(world, amount: str, **kw):
    return evaluate_command(uuid.uuid4(), initiator=world.customer, source=world.source,
                            destination=world.destination, amount=amount, at=NOW, **kw)


def test_low_risk_is_approved_without_alert(handlers):
    world = build_world(handlers)
    add_history(handlers, world, count=6, amount="100.00", start=NOW - timedelta(days=6), step=timedelta(days=1))
    cmd = _cmd(world, "110.00", correlation_id="corr-low-risk-1")
    handlers["fraud.evaluate_payment"](cmd, ctx())

    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.score, a.risk_level, a.decision, a.rule_hits) == (0, "LOW", "APPROVE", [])
    assert a.customer_id == world.customer and a.saga_id == uuid.UUID(cmd.payload["saga_id"])
    assert set(a.features) == {"log_amount", "amount_to_avg_ratio", "hour_sin", "hour_cos", "tx_count_1h",
                               "tx_count_24h", "account_age_days", "is_new_beneficiary", "failed_24h"}
    assert a.explanation["summary"].startswith("Risk score 0/100 (LOW)")
    assert _alert(a.payment_id) is None

    [event] = outbox("fraud.checked")
    checked = FraudChecked.model_validate(event.payload)
    assert (checked.decision, checked.risk_level, checked.risk_score, checked.alert_id) == ("APPROVE", "LOW", 0, None)
    assert checked.saga_id == a.saga_id and checked.step == "FRAUD_CHECK" and checked.assessment_id == a.id
    assert event.key == str(a.payment_id) and event.producer == "fraud-service"
    assert event.causation_id == str(cmd.event_id) and event.correlation_id == "corr-low-risk-1"


def test_medium_risk_creates_informational_auto_approved_alert(handlers):
    world = build_world(handlers)
    cmd = _cmd(world, "5000.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.score, a.risk_level, a.decision) == (40, "MEDIUM", "APPROVE")
    assert {h["rule"] for h in a.rule_hits} == {"LARGE_AMOUNT", "NEW_BENEFICIARY"}
    alert = _alert(a.payment_id)
    assert alert is not None and alert.status == "AUTO_APPROVED"
    assert FraudChecked.model_validate(outbox("fraud.checked")[0].payload).alert_id == alert.id


def test_high_risk_opens_alert_and_requests_review(handlers):
    world = build_world(handlers, source_age_days=2, destination_age_days=1)
    cmd = _cmd(world, "6000.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.score, a.risk_level, a.decision) == (65, "HIGH", "REVIEW")
    alert = _alert(a.payment_id)
    assert alert.status == "OPEN" and alert.saga_id == a.saga_id and alert.risk_score == 65
    assert alert.correlation_id == cmd.correlation_id and alert.explanation["top_factors"]


def test_critical_risk_is_auto_rejected_with_anomaly_points(db):
    consumers = FraudConsumers(SessionLocal, model_provider=lambda: FixedModel(1.0))
    handlers = consumers.handlers()
    world = build_world(handlers, source_age_days=2, destination_age_days=1)
    cmd = _cmd(world, "6000.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.score, a.risk_level, a.decision, a.anomaly_score, a.anomaly_points) == (
        95, "CRITICAL", "REJECT", 1.0, 30)
    assert _alert(a.payment_id).status == "AUTO_REJECTED"


def test_thresholds_from_settings_are_used(handlers):
    with SessionLocal.begin() as s:
        s.execute(text("UPDATE fraud_settings SET medium_threshold=10, high_threshold=20, critical_threshold=40"))
    world = build_world(handlers)
    cmd = _cmd(world, "5000.00")  # 40 points
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.risk_level, a.decision) == ("CRITICAL", "REJECT")


def test_velocity_from_history(handlers):
    world = build_world(handlers)
    add_history(handlers, world, count=5, amount="20.00", start=NOW - timedelta(minutes=9), step=timedelta(minutes=1))
    cmd = _cmd(world, "20.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    hits = {h["rule"]: h for h in _assessment(uuid.UUID(cmd.payload["payment_id"])).rule_hits}
    assert hits["VELOCITY"]["details"]["count"] == 6


def test_duplicate_delivery_is_ignored(handlers):
    world = build_world(handlers)
    cmd = _cmd(world, "50.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    handlers["fraud.evaluate_payment"](cmd, ctx())
    assert _count(FraudAssessment) == 1 and len(outbox("fraud.checked")) == 1


def test_resent_command_reemits_stored_assessment(handlers):
    world = build_world(handlers, source_age_days=2, destination_age_days=1)
    cmd = _cmd(world, "6000.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    again = resend(cmd)
    handlers["fraud.evaluate_payment"](again, ctx())
    assert _count(FraudAssessment) == 1 and _count(FraudAlert) == 1
    first, second = outbox("fraud.checked")
    assert first.event_id != second.event_id and second.causation_id == str(again.event_id)
    p1, p2 = FraudChecked.model_validate(first.payload), FraudChecked.model_validate(second.payload)
    assert (p1.assessment_id, p1.decision, p1.risk_score, p1.alert_id) == (
        p2.assessment_id, p2.decision, p2.risk_score, p2.alert_id)


def test_concurrent_copies_produce_one_assessment(handlers):
    world = build_world(handlers)
    cmd = _cmd(world, "75.00")
    copies = [cmd, resend(cmd), resend(cmd)]
    failed: list = []

    def run(env) -> None:
        try:
            handlers["fraud.evaluate_payment"](env, ctx())
        except RetryableError:
            failed.append(env)

    threads = [threading.Thread(target=run, args=(c,)) for c in copies]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for env in failed:  # what the retry topic would do / retry topic'in yapacağı
        handlers["fraud.evaluate_payment"](env, ctx())
    assert _count(FraudAssessment) == 1
    events = outbox("fraud.checked")
    assert len(events) == 3 and len({FraudChecked.model_validate(e.payload).assessment_id for e in events}) == 1


@pytest.mark.parametrize("forced, level, score, alert_status", [
    ("REJECT", "CRITICAL", 85, "AUTO_REJECTED"),
    ("review", "HIGH", 60, "OPEN"),
])
def test_chaos_override_is_recorded(db, forced, level, score, alert_status):
    chaos = Chaos("fraud", client=FakeRedis({"chaos:fraud:force_fraud_decision": forced}), ttl_cache=0)
    handlers = FraudConsumers(SessionLocal, chaos=chaos, model_provider=lambda: FixedModel(0.0)).handlers()
    world = build_world(handlers)
    add_history(handlers, world, count=1, amount="40.00", start=NOW - timedelta(days=1), step=timedelta(hours=1))
    cmd = _cmd(world, "40.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.decision, a.risk_level, a.score, a.forced_by_simulation) == (forced.upper(), level, score, True)
    override = a.rule_hits[-1]
    assert override["rule"] == "SIMULATION_OVERRIDE" and override["score"] == 0
    assert override["details"]["original_decision"] == "APPROVE" and override["details"]["original_score"] == 0
    assert _alert(a.payment_id).status == alert_status
    assert FraudChecked.model_validate(outbox("fraud.checked")[0].payload).decision == forced.upper()


def test_invalid_chaos_value_is_ignored(db):
    chaos = Chaos("fraud", client=FakeRedis({"chaos:fraud:force_fraud_decision": "MAYBE"}), ttl_cache=0)
    handlers = FraudConsumers(SessionLocal, chaos=chaos, model_provider=lambda: FixedModel(0.0)).handlers()
    world = build_world(handlers)
    cmd = _cmd(world, "10.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    assert _assessment(uuid.UUID(cmd.payload["payment_id"])).forced_by_simulation is False


def test_chaos_unavailable_raises_retryable_and_stores_nothing(db):
    redis = FakeRedis({"chaos:fraud:unavailable": "1"})
    handlers = FraudConsumers(SessionLocal, chaos=Chaos("fraud", client=redis, ttl_cache=0),
                              model_provider=lambda: FixedModel(0.0)).handlers()

    with pytest.raises(RetryableError):
        build_world(handlers)
    redis.values.clear()
    world_ok = build_world(handlers)
    redis.values["chaos:fraud:unavailable"] = "1"
    cmd = _cmd(world_ok, "10.00")
    with pytest.raises(RetryableError):
        handlers["fraud.evaluate_payment"](cmd, ctx())
    assert _count(FraudAssessment) == 0 and outbox("fraud.checked") == []
    redis.values.clear()
    handlers["fraud.evaluate_payment"](cmd, ctx())  # the retry succeeds once the fault clears
    assert _count(FraudAssessment) == 1


def test_message_processor_routes_failures(db):
    redis = FakeRedis()
    consumers = FraudConsumers(SessionLocal, chaos=Chaos("fraud", client=redis, ttl_cache=0),
                               model_provider=lambda: FixedModel(0.0))
    producer = InMemoryProducer()
    processor = MessageProcessor(service="fraud-service", group_id="fraud-service", handlers=consumers.handlers(),
                                 producer=producer, max_retries=1)
    world = build_world(consumers.handlers())
    cmd = _cmd(world, "10.00")
    redis.values["chaos:fraud:unavailable"] = "1"
    assert processor.process("fraud.commands", cmd.key, cmd.to_bytes()) is Outcome.RETRIED
    assert producer.messages[-1].topic == "retry.fraud-service"
    redis.values.clear()
    retry = producer.messages[-1]
    assert processor.process(retry.topic, retry.key, retry.value, retry.headers) is Outcome.PROCESSED
    bad = cmd.model_copy(update={"event_id": uuid.uuid4(), "payload": {**cmd.payload, "amount": 12.5}})
    assert processor.process("fraud.commands", bad.key, bad.to_bytes()) is Outcome.DEAD_LETTERED
    assert producer.messages[-1].topic == "dlq.fraud-service"


def test_rules_only_when_model_missing(db):
    handlers = FraudConsumers(SessionLocal, model_provider=lambda: None).handlers()
    world = build_world(handlers)
    cmd = _cmd(world, "10.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    a = _assessment(uuid.UUID(cmd.payload["payment_id"]))
    assert (a.model_version, a.anomaly_score, a.anomaly_points) == ("rules-only", None, 0)


def test_real_model_scores_and_registers_version(db):
    handlers = FraudConsumers(SessionLocal, model_provider=get_default_model).handlers()
    world = build_world(handlers)
    add_history(handlers, world, count=6, amount="100.00", start=NOW - timedelta(days=6), step=timedelta(days=1))
    normal = _cmd(world, "105.00")
    handlers["fraud.evaluate_payment"](normal, ctx())
    young = build_world(handlers, customer_age_days=0.5, source_age_days=0.2, destination_age_days=0.1)
    odd = evaluate_command(uuid.uuid4(), initiator=young.customer, source=young.source,
                           destination=young.destination, amount="9500.00", at=NOW.replace(hour=3))
    handlers["fraud.evaluate_payment"](odd, ctx())
    a_normal = _assessment(uuid.UUID(normal.payload["payment_id"]))
    a_odd = _assessment(uuid.UUID(odd.payload["payment_id"]))
    assert a_normal.model_version == "iforest-v1" and 0.0 <= a_normal.anomaly_score <= 1.0
    assert a_odd.anomaly_score > a_normal.anomaly_score
    assert a_odd.risk_level == "CRITICAL" and a_normal.risk_level == "LOW"
    with SessionLocal() as s:
        mv = s.get(ModelVersion, "iforest-v1")
        assert mv is not None and mv.model_metadata["educational"] is True


def test_assessment_decisions_are_immutable(handlers):
    world = build_world(handlers)
    cmd = _cmd(world, "10.00")
    handlers["fraud.evaluate_payment"](cmd, ctx())
    pid = cmd.payload["payment_id"]
    for statement in ("UPDATE fraud_assessments SET decision='REJECT' WHERE payment_id=:p",
                      "UPDATE fraud_assessments SET score=99 WHERE payment_id=:p",
                      "DELETE FROM fraud_assessments WHERE payment_id=:p"):
        with pytest.raises(DBAPIError, match=r"immutable|append-only"), SessionLocal.begin() as s:
            s.execute(text(statement), {"p": pid})
    with SessionLocal.begin() as s:
        s.execute(text("UPDATE fraud_assessments SET llm_explanation='{\"source\": \"template\"}' WHERE payment_id=:p"),
                  {"p": pid})
    assert _assessment(uuid.UUID(pid)).llm_explanation == {"source": "template"}


def test_naive_requested_at_is_treated_as_utc(handlers):
    world = build_world(handlers)
    cmd = evaluate_command(uuid.uuid4(), initiator=world.customer, source=world.source,
                           destination=world.destination, amount="10.00", at=NOW.replace(tzinfo=None))
    handlers["fraud.evaluate_payment"](cmd, ctx())
    assert _assessment(uuid.UUID(cmd.payload["payment_id"])).risk_level in {"LOW", "MEDIUM"}
