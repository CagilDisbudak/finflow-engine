"""LLM provider abstraction with fake clients (no network) and template fallback.

Sahte istemcilerle (ağ yok) LLM sağlayıcı soyutlaması ve şablona geri dönüş.
"""

from __future__ import annotations

import json
import re
import uuid
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import httpx2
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


class FakeMessages:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response = response
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.response


class FakeAnthropicClient:
    def __init__(self, **kwargs: Any) -> None:
        self.messages = FakeMessages(**kwargs)


def message(*blocks: Any, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def test_anthropic_request_shape_and_text_extraction():
    client = FakeAnthropicClient(response=message(SimpleNamespace(type="thinking", thinking=""),
                                                  text_block("English part."), text_block("\n---\nTürkçe kısım.")))
    provider = llm.AnthropicProvider(model="claude-opus-5-5", client=client)
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    call = client.messages.calls[0]
    assert call["model"] == "claude-opus-5-5" and call["max_tokens"] == 700
    assert "do not decide" in call["system"] and "Turkish" in call["system"]
    assert call["messages"][0]["role"] == "user" and json.loads(call["messages"][0]["content"]) == PAYLOAD
    assert result["source"] == "llm" and result["provider"] == "anthropic" and result["model"] == "claude-opus-5-5"
    assert result["text_en"] == "English part." and result["text_tr"] == "Türkçe kısım."
    assert result["influences_decision"] is False


@pytest.mark.parametrize("response", [message(text_block("  ")), message(text_block("x"), stop_reason="refusal")])
def test_anthropic_empty_or_refused_response_falls_back(response):
    provider = llm.AnthropicProvider(model="m", client=FakeAnthropicClient(response=response))
    with pytest.raises(llm.LLMError):
        provider.complete("s", "u")
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    assert result["source"] == "template" and result["fallback_reason"] == "llm_error: LLMError"
    assert result["model"] is None and "72/100" in result["text"]


_REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize("error", [
    anthropic.APITimeoutError(request=_REQ),
    anthropic.APIConnectionError(request=_REQ),
    anthropic.APIStatusError("overloaded", response=httpx2.Response(529, request=_REQ), body=None),
    anthropic.AnthropicError("misconfigured"),
])
def test_anthropic_sdk_errors_become_llm_errors(error):
    provider = llm.AnthropicProvider(model="m", client=FakeAnthropicClient(error=error))
    with pytest.raises(llm.LLMError):
        provider.complete("s", "u")


def test_generator_never_raises_on_unexpected_errors():
    provider = llm.AnthropicProvider(model="m", client=FakeAnthropicClient(error=RuntimeError("boom")))
    result = llm.ExplanationGenerator(provider).generate(PAYLOAD, enabled=True)
    assert result["source"] == "template" and result["fallback_reason"] == "llm_error: RuntimeError"


def test_disabled_or_missing_provider_uses_template():
    client = FakeAnthropicClient(response=message(text_block("never used")))
    disabled = llm.ExplanationGenerator(llm.AnthropicProvider(model="m", client=client)).generate(PAYLOAD,
                                                                                                  enabled=False)
    assert disabled["source"] == "template" and disabled["fallback_reason"] == "llm_disabled"
    assert client.messages.calls == []
    none = llm.ExplanationGenerator(None).generate(PAYLOAD, enabled=True)
    assert none["source"] == "template" and none["provider"] == "none" and none["fallback_reason"] == "provider_none"
    assert none["text_tr"] and "YÜKSEK" in none["text_tr"]


def test_anthropic_client_is_built_lazily_with_timeout(monkeypatch):
    created: dict[str, Any] = {}

    class Recorder:
        def __init__(self, **kwargs: Any) -> None:
            created.update(kwargs)
            self.messages = FakeMessages(response=message(text_block("ok")))

    monkeypatch.setattr(anthropic, "Anthropic", Recorder)
    provider = llm.AnthropicProvider(model="claude-opus-5-5", api_key="test-key", timeout=20.0)
    assert created == {}
    assert provider.complete("s", "u") == "ok"
    assert created == {"timeout": 20.0, "max_retries": 0, "api_key": "test-key"}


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
    anth = llm.build_provider(Settings(fraud_llm_provider="anthropic", anthropic_api_key="k"))
    assert isinstance(anth, llm.AnthropicProvider) and anth.model == "claude-opus-5-5" and anth.timeout == 20.0
    assert llm.build_provider(Settings(fraud_llm_provider="openai_compatible")) is None  # base URL missing
    oai = llm.build_provider(Settings(fraud_llm_provider="openai_compatible", fraud_llm_base_url="http://x",
                                      fraud_llm_model="llama"))
    assert isinstance(oai, llm.OpenAICompatibleProvider) and oai.model == "llama"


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
