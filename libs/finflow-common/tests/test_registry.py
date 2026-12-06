"""Schema registry: generated JSON Schemas, snapshots, compatibility rules, relay headers.

Şema kaydı: üretilen JSON Schema'lar, anlık görüntüler, uyumluluk kuralları, relay başlıkları."""

import copy
import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from finflow_common.events import new_event
from finflow_common.events.catalog import EVENT_TYPES
from finflow_common.events.registry import (
    _IDS,
    RegistryClient,
    _close,
    _inline_refs,
    all_schemas,
    drift,
    enum_problems,
    event_schema,
    schema_headers,
    subject_for,
)

REPO = Path(__file__).resolve().parents[3]
SNAPSHOTS = REPO / "contracts" / "schemas"
REGISTRY = os.getenv("SCHEMA_REGISTRY_URL_TEST", "http://localhost:18081")


def test_every_catalog_entry_has_one_subject_per_version():
    schemas = all_schemas()
    assert len(schemas) == len(EVENT_TYPES)
    assert subject_for("funds.reserved", 1) in schemas


def test_snapshots_match_the_code():
    """A changed event model must come with regenerated snapshots (`make schemas`) – the contract diff is reviewed.
    Değişen olay modeli yeniden üretilmiş anlık görüntülerle gelmeli (`make schemas`)."""
    assert drift(SNAPSHOTS) == []


def test_schemas_are_self_contained_and_closed():
    for subject, schema in all_schemas().items():
        text = str(schema)
        assert "$ref" not in text and "$defs" not in text, subject
        assert schema["additionalProperties"] is False
        assert schema["properties"]["payload"]["additionalProperties"] is False, subject


def test_real_envelopes_validate_against_their_schema():
    jsonschema = pytest.importorskip("jsonschema")
    env = new_event("payment.requested", {
        "payment_id": uuid.uuid4(), "payment_type": "TRANSFER", "initiator_id": uuid.uuid4(),
        "source_account_id": uuid.uuid4(), "destination_account_id": uuid.uuid4(), "amount": Decimal("12.50"),
        "currency": "USD", "requested_at": datetime.now(UTC)}, producer="payment-service", key="p1")
    jsonschema.validate(env.model_dump(mode="json"), event_schema(EVENT_TYPES["payment.requested"]))
    wrong = env.model_dump(mode="json") | {"event_type": "funds.reserved"}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(wrong, event_schema(EVENT_TYPES["payment.requested"]))


def test_inline_refs_and_close():
    schema = {"type": "object", "properties": {"a": {"$ref": "#/$defs/A", "description": "kept"}},
              "$defs": {"A": {"type": "object", "properties": {"s": {"$ref": "#/$defs/S"}}},
                        "S": {"type": "string", "enum": ["X"]}}}
    out = _close(_inline_refs(schema))
    assert out == {"type": "object", "additionalProperties": False, "properties": {"a": {
        "type": "object", "additionalProperties": False, "description": "kept",
        "properties": {"s": {"type": "string", "enum": ["X"]}}}}}


def test_enum_values_may_be_added_but_not_removed():
    old = {"properties": {"payload": {"properties": {"step": {"anyOf": [{"enum": ["A", "B"]}, {"type": "null"}]}}}}}
    wider = copy.deepcopy(old)
    wider["properties"]["payload"]["properties"]["step"]["anyOf"][0]["enum"] = ["A", "B", "C"]
    narrower = copy.deepcopy(old)
    narrower["properties"]["payload"]["properties"]["step"]["anyOf"][0]["enum"] = ["A"]
    assert enum_problems(old, wider) == []
    assert enum_problems(old, narrower) == ["$.payload.step[anyOf0]: enum values removed ['B']"]


def test_schema_headers_are_optional_and_cached(monkeypatch):
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="c1")
    _IDS.reset()
    monkeypatch.delenv("SCHEMA_REGISTRY_URL", raising=False)
    assert schema_headers(env) == []
    calls = []
    monkeypatch.setenv("SCHEMA_REGISTRY_URL", "http://registry.invalid")
    monkeypatch.setattr(RegistryClient, "lookup", lambda self, subject, schema: calls.append(subject) or 42)
    expected = [("schema_subject", b"finflow.customer.registered.v1"), ("schema_id", b"42")]
    assert schema_headers(env) == expected
    assert schema_headers(env) == expected
    assert calls == ["finflow.customer.registered.v1"]  # looked up once
    _IDS.reset()


def test_registry_outage_never_blocks_publishing(monkeypatch):
    env = new_event("customer.registered", {"customer_id": uuid.uuid4(), "registered_at": datetime.now(UTC)},
                    producer="identity-service", key="c1")
    _IDS.reset()
    monkeypatch.setenv("SCHEMA_REGISTRY_URL", "http://registry.invalid")
    calls = []

    def down(self, subject, schema):
        calls.append(subject)
        raise httpx.ConnectError("down")

    monkeypatch.setattr(RegistryClient, "lookup", down)
    assert schema_headers(env) == [("schema_subject", b"finflow.customer.registered.v1")]
    assert schema_headers(env) == [("schema_subject", b"finflow.customer.registered.v1")]
    assert len(calls) == 1  # negative cache: no lookup storm while the registry is down
    _IDS.reset()


# ----------------------------------------------------------------------------- against a running registry
@pytest.fixture()
def registry():
    client = RegistryClient(REGISTRY, timeout=3)
    try:
        client.wait_ready(retries=1)
    except Exception as exc:  # pragma: no cover
        pytest.skip(f"schema registry unavailable: {exc}")
    yield client
    client.close()


@pytest.mark.kafka
def test_registry_accepts_an_optional_field_and_rejects_breaking_changes(registry):
    from finflow_common.events.registry import register_all

    spec = EVENT_TYPES["funds.reserved"]
    subject = f"test.{uuid.uuid4().hex[:8]}.funds.reserved.v1"
    base = event_schema(spec)
    try:  # always delete the test subject: keeps the dev registry clean / geliştirme kaydı temiz kalır
        _check_evolution(registry, subject, base, register_all)
    finally:
        registry.delete_subject(subject)


def _check_evolution(registry, subject, base, register_all):
    ids, problems = register_all(registry, {subject: base})
    assert problems == [] and ids[subject] > 0
    assert register_all(registry, {subject: base})[0] == ids  # idempotent

    optional = copy.deepcopy(base)
    optional["properties"]["payload"]["properties"]["note"] = {"anyOf": [{"type": "string"}, {"type": "null"}],
                                                              "default": None}
    assert registry.check(subject, optional) == []

    required = copy.deepcopy(optional)
    required["properties"]["payload"]["required"] = [*required["properties"]["payload"].get("required", []), "note"]
    required["properties"]["payload"]["properties"]["note"] = {"type": "string"}
    assert registry.check(subject, required)

    removed = copy.deepcopy(base)
    removed["properties"]["payload"]["properties"].pop(next(iter(base["properties"]["payload"]["properties"])))
    assert registry.check(subject, removed)
