"""LLM provider abstraction with fake clients (no network) and template fallback.

Sahte istemcilerle (ağ yok) LLM sağlayıcı soyutlaması ve şablona geri dönüş.
"""

from __future__ import annotations

import json
import re
import uuid
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from fraud_service.config import Settings
from fraud_service.services import llm

PAYLOAD = {
    "context": "FinFlow educational banking simulation", "payment_type": "TRANSFER", "amount": "9000.00",
    "currency": "USD", "risk_score": 72, "risk_level": "HIGH", "decision": "REVIEW", "anomaly_score": 0.61,
    "anomaly_points": 24, "model_version": "iforest-v1", "features": {"log_amount": 9.1},
    "rule_hits": [{"rule": "LARGE_AMOUNT", "score": 30, "description": "Amount is large",
                   "description_tr": "Tutar yüksek", "details": {}}],
}
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


class FakeProvider:
    """In-memory provider: records calls, returns ``text`` or raises ``error``. / Bellek içi sahte sağlayıcı."""

    name = "fake"

    def __init__(self, text: str = "ok", error: Exception | None = None) -> None:
        self.model = "fake-model"
        self.text = text
        self.error = error
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, user_content: str) -> str:
        self.calls.append((system, user_content))
        if self.error is not None:
            raise self.error
        return self.text


def test_generator_sends_system_prompt_and_payload_and_splits_languages():
    provider = FakeProvider(text="English part.\n---\nTürkçe kısım.")
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    system, content = provider.calls[0]
    assert "do not decide" in system and "Turkish" in system
    assert json.loads(content) == PAYLOAD
    assert result["source"] == "llm" and result["provider"] == "fake" and result["model"] == "fake-model"
    assert result["text_en"] == "English part." and result["text_tr"] == "Türkçe kısım."
    assert result["influences_decision"] is False


def test_generator_never_raises_on_unexpected_errors():
    provider = FakeProvider(error=RuntimeError("boom"))
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    assert result["source"] == "template" and result["fallback_reason"] == "llm_error: RuntimeError"
    assert result["model"] is None and "72/100" in result["text"]


def test_disabled_or_missing_provider_uses_template():
    provider = FakeProvider(text="never used")
    disabled = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=False)
    assert disabled["source"] == "template" and disabled["fallback_reason"] == "llm_disabled"
    assert provider.calls == []
    none = llm.ExplanationGenerator(None).generate(PAYLOAD, enabled=True)
    assert none["source"] == "template" and none["provider"] == "none" and none["fallback_reason"] == "provider_none"
    assert none["text_tr"] and "YÜKSEK" in none["text_tr"]


def _transport(status: int, body: Any, seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handler)


def test_openai_compatible_success():
    seen: list[httpx.Request] = []
    provider = llm.OpenAICompatibleProvider(
        base_url="http://llm.test/v1/", model="local-model", api_key="k",
        transport=_transport(200, {"choices": [{"message": {"content": "EN\n---\nTR"}}]}, seen))
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    assert result["source"] == "llm" and result["text_tr"] == "TR"
    request = seen[0]
    assert str(request.url) == "http://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer k"
    body = json.loads(request.content)
    assert body["max_tokens"] == 700 and body["messages"][0]["role"] == "system"


@pytest.mark.parametrize("status, body", [(500, {"error": "x"}), (200, {"unexpected": True}),
                                          (200, {"choices": [{"message": {"content": ""}}]})])
def test_openai_compatible_failures_fall_back(status, body):
    provider = llm.OpenAICompatibleProvider(base_url="http://llm.test", model="m",
                                            transport=_transport(status, body, []))
    assert llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)["source"] == "template"


def test_openai_compatible_transport_error():
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    provider = llm.OpenAICompatibleProvider(base_url="http://llm.test", model="m", transport=httpx.MockTransport(boom))
    with pytest.raises(llm.LLMError):
        provider.complete("s", "u")


def test_build_provider_from_settings():
    assert llm.build_provider(Settings(fraud_llm_provider="none")) is None
    assert llm.build_provider(Settings(fraud_llm_provider="openai_compatible")) is None  # base URL missing
    oai = llm.build_provider(Settings(fraud_llm_provider="openai_compatible", fraud_llm_base_url="http://x",
                                      fraud_llm_model="llama"))
    assert isinstance(oai, llm.OpenAICompatibleProvider) and oai.model == "llama" and oai.timeout == 20.0


def test_payload_contains_no_identifiers():
    hit_id = str(uuid.uuid4())
    assessment = SimpleNamespace(
        rule_hits=[{"rule": "NEW_BENEFICIARY", "score": 10, "description": "d", "description_tr": "t",
                    "details": {"destination_account_id": hit_id, "ref": hit_id, "count": 2,
                                "email": "a@b.test", "nested": [hit_id, 3]}}],
        payment_type="TRANSFER", amount=__import__("decimal").Decimal("9000.0000"), currency="USD", score=72,
        risk_level="HIGH", decision="REVIEW", anomaly_score=0.61, anomaly_points=24, model_version="iforest-v1",
        features={"log_amount": 9.105, "tx_count_1h": 1.0}, payment_id=uuid.uuid4(), customer_id=uuid.uuid4(),
    )
    payload = llm.build_llm_payload(assessment, SimpleNamespace(status="OPEN"),
                                    {"medium_threshold": 30, "high_threshold": 60, "critical_threshold": 85})
    text = json.dumps(payload)
    assert not UUID_RE.search(text) and "a@b.test" not in text
    assert payload["amount"] == "9000.00" and payload["rule_hits"][0]["details"] == {"count": 2, "nested": [3]}
    assert "payment_id" not in payload and "customer_id" not in payload
