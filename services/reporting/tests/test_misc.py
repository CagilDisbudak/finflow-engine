"""Helpers, Celery tasks and the worker command. / Yardımcılar, Celery görevleri ve işçi komutu."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from rest_framework.exceptions import ValidationError

from finflow_common.messaging.producer import InMemoryProducer

from events.consumers import build_processor
from events.models import EventLog
from reporting_service.api_utils import (
    isoformat,
    parse_bound,
    parse_bucket,
    parse_day,
    parse_format,
    parse_uuid_param,
    parse_window,
    try_uuid,
)
from reporting_service.settings import normalize_db_url
from tests.factories import payment_requested


def test_parse_bound_variants():
    assert parse_bound("2026-12-05", "d") == datetime(2026, 12, 5, tzinfo=UTC)
    assert parse_bound("2026-12-05", "d", end=True) == datetime(2026, 12, 6, tzinfo=UTC)
    assert parse_bound("2026-12-05T10:00:00Z", "d") == datetime(2026, 12, 5, 10, tzinfo=UTC)
    # "+03:00" arrives as " 03:00" after URL decoding / URL çözümlemesinden sonra boşluk olur
    assert parse_bound("2026-12-05T10:00:00 03:00", "d") == datetime(2026, 12, 5, 7, tzinfo=UTC)
    assert parse_bound("2026-12-05T10:00:00", "d", end=True) == datetime(2026, 12, 5, 10, 0, 0, 1, tzinfo=UTC)
    assert parse_bound(None, "d") is None and parse_bound("", "d") is None
    for bad in ("tomorrow", "2026-13-45", "2026-12-05T25:00:00"):
        with pytest.raises(ValidationError):
            parse_bound(bad, "d")


def test_other_param_parsers():
    assert parse_window(None) == ("24h", timedelta(hours=24))
    assert parse_bucket(None, "7d") == ("6h", 21600)
    assert parse_format("CSV") == "csv"
    assert parse_day("2026-12-05T10:00:00Z", "d").isoformat() == "2026-12-05"
    assert parse_day(None, "d") is None
    u = uuid.uuid4()
    assert parse_uuid_param(str(u), "x") == u and parse_uuid_param("", "x") is None
    assert try_uuid("nope") is None and try_uuid(str(u)) == u
    assert isoformat(None) is None
    assert isoformat(datetime(2026, 12, 5, 10)) == "2026-12-05T10:00:00Z"
    for fn, arg in ((parse_day, "12/05/2026"), (parse_uuid_param, "zz")):
        with pytest.raises(ValidationError):
            fn(arg, "f")


def test_normalize_db_url():
    assert normalize_db_url("postgresql+psycopg://u:p@h:1/db") == "postgresql://u:p@h:1/db"
    assert normalize_db_url("postgres+psycopg2://u:p@h/db") == "postgresql://u:p@h/db"


@pytest.mark.django_db
def test_purge_task(settings):
    from events.tasks import purge_event_log

    settings.EVENT_LOG_RETENTION_DAYS = 14
    env = payment_requested(uuid.uuid4(), initiator=uuid.uuid4(), src=None, dst=uuid.uuid4(),
                            requested_at=datetime.now(UTC) - timedelta(days=30))
    build_processor(InMemoryProducer()).process("payment.requested", env.key, env.to_bytes(), [])
    assert purge_event_log.delay().get() == 1
    assert not EventLog.objects.exists()


def test_run_worker_command_registers_loops(monkeypatch):
    from django.core.management import call_command

    from events.management.commands import run_worker

    started = {}

    class FakeWorker:
        def __init__(self, name):
            started["name"] = name
            started["loops"] = []

        def add(self, name, target):
            started["loops"].append(name)

        def run(self):
            started["ran"] = True

    monkeypatch.setattr(run_worker, "Worker", FakeWorker)
    call_command("run_worker")
    assert started == {"name": "reporting-worker", "loops": ["kafka-consumer", "outbox-relay"], "ran": True}
    call_command("run_worker", "--no-relay")
    assert started["loops"] == ["kafka-consumer"]
