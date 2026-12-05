"""Alembic migration smoke test against real PostgreSQL. / Gerçek PostgreSQL üzerinde migrasyon testi."""

from sqlalchemy import inspect, text

from fraud_service.db import engine


def test_schema_created(db):
    names = set(inspect(engine).get_table_names())
    assert {"fraud_assessments", "fraud_alerts", "fraud_settings", "outbox_messages", "processed_events"} <= names
    with engine.connect() as conn:
        row = conn.execute(text("SELECT medium_threshold, high_threshold, critical_threshold FROM fraud_settings"))
        assert row.one() == (30, 60, 85)
