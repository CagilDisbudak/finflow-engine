"""Probes, metrics, OpenAPI, chaos middleware, worker wiring and the ``run_worker`` command.

Sağlık uç noktaları, metrikler, OpenAPI, chaos ara katmanı, worker kurulumu ve ``run_worker`` komutu.
"""

from __future__ import annotations

import threading
import uuid
from typing import Any

import pytest
from account_helpers import create_account, envelope, fake_chaos, outbox_envelopes, reserve_cmd
from django.core.management import call_command
from django.db import close_old_connections
from finflow_common.auth.principal import Principal
from finflow_common.events.schemas import Role
from finflow_common.messaging.consumer import MessageContext
from finflow_common.messaging.producer import InMemoryProducer
from finflow_common.outbox.django_app.models import OutboxMessage
from rest_framework.test import APIClient

from account_service import middleware
from accounts import worker as worker_module
from accounts.consumers import build_handlers
from accounts.management.commands import run_worker
from accounts.services import lifecycle


@pytest.mark.django_db
def test_health_and_metrics() -> None:
    client = APIClient()
    live = client.get("/health/live")
    assert live.status_code == 200 and live.json() == {"status": "ok", "service": "account-service"}
    ready = client.get("/health/ready")
    assert ready.status_code == 200 and ready.json()["checks"] == {"database": "ok"}
    metrics = client.get("/metrics")
    assert metrics.status_code == 200 and b"finflow_http_requests_total" in metrics.content


@pytest.mark.django_db
def test_openapi_lists_public_paths_only() -> None:
    response = APIClient().get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    paths = set(schema["paths"])
    assert {"/api/v1/accounts", "/api/v1/accounts/{id}", "/api/v1/accounts/{id}/balance",
            "/api/v1/accounts/{id}/transactions", "/api/v1/accounts/{id}/freeze", "/api/v1/accounts/{id}/unfreeze",
            "/api/v1/accounts/{id}/close", "/api/v1/accounts/lookup"} <= {p.rstrip("/") for p in paths}
    assert not any(p.startswith("/internal") for p in paths)
    assert schema["components"]["securitySchemes"]["bearerAuth"]["scheme"] == "bearer"
    amount = schema["components"]["schemas"]["Account"]["properties"]["available_balance"]
    assert amount["type"] == "string"


# ------------------------------------------------------------------------------------------- chaos
@pytest.fixture()
def chaos_api(monkeypatch: pytest.MonkeyPatch) -> Any:
    def install(**faults: str) -> None:
        monkeypatch.setattr(middleware, "api_chaos", lambda: fake_chaos(**faults))

    return install


@pytest.mark.django_db
def test_chaos_unavailable_returns_503_for_public_api_only(chaos_api, client_for) -> None:  # noqa: ANN001
    chaos_api(unavailable="1")
    response = client_for().get("/api/v1/accounts")
    assert response.status_code == 503 and response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert APIClient().get("/health/live").status_code == 200
    internal = APIClient()
    internal.credentials(HTTP_X_INTERNAL_TOKEN="test-internal-token")
    assert internal.get("/internal/v1/outbox/stats").status_code == 200


@pytest.mark.django_db
def test_chaos_delay_delays_the_response(chaos_api, client_for, monkeypatch) -> None:  # noqa: ANN001
    sleeps: list[float] = []
    monkeypatch.setattr(middleware.time, "sleep", sleeps.append)
    chaos_api(delay_ms="1500")
    assert client_for().get("/api/v1/accounts").status_code == 200
    assert sleeps == [1.5]
    chaos_api(delay_ms="abc")
    assert client_for().get("/api/v1/accounts").status_code == 200
    assert sleeps == [1.5]


def test_default_api_chaos_is_disabled_without_env() -> None:
    middleware.api_chaos.cache_clear()
    try:
        assert middleware.api_chaos().enabled is False
    finally:
        middleware.api_chaos.cache_clear()


# ------------------------------------------------------------------------------------------- worker
@pytest.mark.django_db(transaction=True)
def test_relay_publishes_outbox_rows_in_order() -> None:
    lifecycle.create_account(Principal(user_id=uuid.uuid4(), role=Role.CUSTOMER), account_type="WALLET",
                             currency="USD")
    producer = InMemoryProducer()
    relay = worker_module.ConnectionSafeOutboxRelay(producer, "account-service")
    assert relay.run_once() == 2
    assert [m.topic for m in producer.messages] == ["account.created", "audit.recorded"]
    assert set(OutboxMessage.objects.values_list("status", flat=True)) == {"PUBLISHED"}
    assert relay.run_once() == 0


@pytest.mark.django_db(transaction=True)
def test_worker_handlers_manage_connections_between_messages() -> None:
    account = create_account(available="100")
    handlers = build_handlers(chaos=fake_chaos(), manage_connections=True)
    ctx = MessageContext(topic="account.commands", original_topic="account.commands")
    handlers["account.reserve_funds"](envelope("account.reserve_funds", reserve_cmd(account, "10.00")), ctx)
    close_old_connections()
    assert [e.event_type for e in outbox_envelopes()] == ["funds.reserved"]


def test_build_worker_registers_consumer_and_relay(monkeypatch) -> None:  # noqa: ANN001
    created: list[str] = []

    def factory(client_id: str) -> InMemoryProducer:
        created.append(client_id)
        return InMemoryProducer()

    runners: list[Any] = []

    class FakeRunner:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.stop_event: threading.Event | None = None
            runners.append(self)

        def run(self) -> None:
            assert self.stop_event is not None

    monkeypatch.setattr(worker_module, "KafkaConsumerRunner", FakeRunner)
    worker = worker_module.build_worker(producer_factory=factory, chaos=fake_chaos())
    names = [name for name, _ in worker._targets]
    assert names == ["account-commands-consumer", "outbox-relay"]
    assert created == ["account-service-outbox"]

    consumer_target = dict(worker._targets)["account-commands-consumer"]
    consumer_target(threading.Event())  # builds the runner through the factory and runs it
    [runner] = runners
    assert runner.kwargs["group_id"] == "account-service"
    assert runner.kwargs["topics"] == ["account.commands"]
    processor = runner.kwargs["processor"]
    assert set(processor.handlers) == {"account.validate_payment", "account.reserve_funds", "account.release_funds",
                                       "account.capture_funds", "account.credit_funds"}
    assert created == ["account-service-outbox", "account-service-consumer"]


def test_build_worker_defaults_use_kafka_producer(monkeypatch) -> None:  # noqa: ANN001
    made: list[tuple] = []

    class FakeKafkaProducer(InMemoryProducer):
        def __init__(self, bootstrap: str, client_id: str, service: str | None = None) -> None:
            super().__init__()
            made.append((bootstrap, client_id, service))

    monkeypatch.setattr(worker_module, "KafkaProducer", FakeKafkaProducer)
    worker_module.build_worker()
    assert made == [("localhost:19094", "account-service-outbox", "account-service")]


def test_run_worker_command(monkeypatch) -> None:  # noqa: ANN001
    calls: dict[str, Any] = {}

    class FakeWorker:
        def run(self, metrics_port: int | None = None) -> None:
            calls["metrics_port"] = metrics_port

    monkeypatch.setattr(run_worker, "build_worker", lambda: FakeWorker())
    monkeypatch.setattr(run_worker, "configure_logging", lambda service: calls.setdefault("logging", service))
    monkeypatch.setattr(run_worker, "configure_tracing", lambda service: calls.setdefault("tracing", service))
    call_command("run_worker")
    assert calls == {"logging": "account-service", "tracing": "account-service", "metrics_port": 9100}
