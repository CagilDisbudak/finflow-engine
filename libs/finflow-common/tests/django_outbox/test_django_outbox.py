"""Django outbox/inbox against real PostgreSQL (runs in a subprocess with its own settings).

Gerçek PostgreSQL üzerinde Django outbox/inbox testi (kendi ayarlarıyla ayrı süreçte çalışır).
"""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

ADMIN = os.getenv("TEST_DB_ADMIN_URL", "postgresql+psycopg://finflow:finflow@localhost:15432/finflow")

SCRIPT = textwrap.dedent('''
    import threading, uuid
    from datetime import UTC, datetime, timedelta
    import django
    from django.conf import settings
    settings.configure(
        INSTALLED_APPS=["finflow_common.outbox.django_app"], USE_TZ=True,
        DATABASES={"default": {"ENGINE": "django.db.backends.postgresql", "NAME": "test_finflow_common_dj",
                               "USER": "finflow", "PASSWORD": "finflow", "HOST": "localhost", "PORT": "15432"}})
    django.setup()
    from django.core.management import call_command
    from django.db import transaction, connection
    call_command("migrate", verbosity=0)
    from finflow_common.events import new_event
    from finflow_common.messaging.producer import InMemoryProducer
    from finflow_common.outbox.django_app.models import OutboxMessage
    from finflow_common.outbox.django_app.services import DjangoOutboxRelay, add_to_outbox, claim_event, outbox_stats

    def ev(i):
        return new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                         producer="identity-service", key=f"k{i}")

    with transaction.atomic():
        for i in range(3):
            add_to_outbox(ev(i))
    try:
        with transaction.atomic():
            add_to_outbox(ev(99))
            raise RuntimeError("rollback")
    except RuntimeError:
        pass
    assert outbox_stats("t")["pending"] == 3, outbox_stats("t")
    producer = InMemoryProducer(); producer.fail = True
    relay = DjangoOutboxRelay(producer, "t")
    assert relay.run_once() == 0
    row = OutboxMessage.objects.order_by("id").first()
    assert row.attempts == 1 and row.last_error
    OutboxMessage.objects.update(available_at=datetime.now(UTC) - timedelta(seconds=5))
    producer.fail = False
    assert relay.run_once() == 3
    assert [m.key for m in producer.messages] == ["k0", "k1", "k2"]
    assert outbox_stats("t")["published"] == 3

    e = ev(7)
    results = []
    barrier = threading.Barrier(6)
    def worker():
        barrier.wait()
        with transaction.atomic():
            results.append(claim_event("consumer-a", e))
        connection.close()
    ts = [threading.Thread(target=worker) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert results.count(True) == 1, results
    with transaction.atomic():
        assert claim_event("consumer-a", e) is False
        assert claim_event("consumer-b", e) is True
    print("DJANGO_OUTBOX_OK")
''')


def test_django_outbox_and_inbox():
    engine = create_engine(ADMIN, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as c:
            c.execute(text("DROP DATABASE IF EXISTS test_finflow_common_dj WITH (FORCE)"))
            c.execute(text("CREATE DATABASE test_finflow_common_dj"))
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"PostgreSQL unavailable: {exc}")
    root = Path(__file__).resolve().parents[2]
    proc = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True, cwd=root, timeout=120)
    assert "DJANGO_OUTBOX_OK" in proc.stdout, proc.stdout + proc.stderr
