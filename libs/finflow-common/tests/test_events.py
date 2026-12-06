import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from finflow_common.events import EVENT_TYPES, TOPICS, EventEnvelope, new_event
from finflow_common.events.catalog import all_topic_names
from finflow_common.events.docgen import render


def _reserved_payload(**over):
    p = dict(saga_id=uuid.uuid4(), payment_id=uuid.uuid4(), step="RESERVE_FUNDS", operation_id="op",
             reservation_id=uuid.uuid4(), account_id=uuid.uuid4(), amount="200", currency="USD",
             available_balance_after="800")
    p.update(over)
    return p


def test_envelope_roundtrip_and_headers():
    env = new_event("funds.reserved", _reserved_payload(), producer="account-service", key="k1",
                    correlation_id="corr-123456", causation_id="cause-1")
    again = EventEnvelope.from_bytes(env.to_bytes())
    assert again == env
    assert again.payload["amount"] == "200.00"
    headers = dict(env.kafka_headers())
    assert headers["event_type"] == b"funds.reserved"
    assert headers["correlation_id"] == b"corr-123456"


def test_payload_rejects_float_amount():
    with pytest.raises(ValidationError):
        new_event("funds.reserved", _reserved_payload(amount=200.0), producer="x", key="k")


def test_every_event_maps_to_a_topic_and_docs_render():
    for spec in EVENT_TYPES.values():
        assert spec.topic in TOPICS
    assert "retry.orchestrator-service" in all_topic_names()
    assert "funds.reserved" in render()


def test_tolerant_reader_ignores_unknown_fields():
    model = EVENT_TYPES["customer.registered"].model
    parsed = model.model_validate({"customer_id": str(uuid.uuid4()), "registered_at": datetime.now(UTC).isoformat(),
                                   "future_field": 1})
    assert not hasattr(parsed, "future_field")


def test_helm_topic_list_matches_the_catalog():
    """The Helm chart's KafkaTopic resources come from files/topics.json – it must follow the catalog.
    Helm chart'ının KafkaTopic kaynakları files/topics.json'dan gelir – katalogla aynı kalmalı.
    Regenerate / yeniden üret: python -m finflow_common.messaging.topics --json > deploy/helm/finflow/files/topics.json"""
    import json
    from pathlib import Path

    from finflow_common.messaging.topics import topic_specs

    path = Path(__file__).resolve().parents[3] / "deploy" / "helm" / "finflow" / "files" / "topics.json"
    assert json.loads(path.read_text()) == topic_specs()
