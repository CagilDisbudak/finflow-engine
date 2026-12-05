"""Optional LLM explanations for analysts. They NEVER influence decisions, balances or the saga.

Analistler için isteğe bağlı LLM açıklamaları. Kararları, bakiyeleri veya saga akışını ASLA etkilemez.

Providers (``FRAUD_LLM_PROVIDER``): ``none`` | ``anthropic`` (official ``anthropic`` SDK) |
``openai_compatible`` (``FRAUD_LLM_BASE_URL`` + ``FRAUD_LLM_API_KEY``, ``/chat/completions``).
Only non-PII data is sent: features, rule hits and scores – no names, e-mails, account numbers or ids.
Yalnızca kişisel olmayan veri gönderilir. On ``none`` or any failure a deterministic template is used
(``source = "template"``). / Sağlayıcı yoksa veya hata olursa deterministik şablon kullanılır.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Protocol

import httpx

from finflow_common.logging import get_logger
from finflow_common.money import format_amount
from fraud_service.config import Settings
from fraud_service.domain.explanation import template_narrative

log = get_logger(__name__)

MAX_TOKENS = 700
SEPARATOR = "---"

SYSTEM_PROMPT = (
    "You are an assistant for fraud analysts in FinFlow, an EDUCATIONAL banking simulation with no real money. "
    "You receive a JSON object with non-personal features, rule hits and scores that a deterministic rules engine "
    "and an Isolation Forest trained on synthetic data already produced for one payment. Explain in plain language "
    "why the payment received this risk level and which factors matter most, referring only to facts in the input. "
    "You do not decide: never recommend approving or rejecting, never state that fraud is certain, and remind the "
    "reader that an analyst makes the final call. Keep each language under 150 words. Output the explanation in "
    f"English first, then a line containing only '{SEPARATOR}', then the same explanation in Turkish."
)

_PII_KEY = re.compile(r"(^|_)(id|ids|email|name|first_name|last_name|phone|account_number|iban|address)$", re.I)


class LLMError(Exception):
    """Provider failure → caller falls back to the template. / Sağlayıcı hatası → şablona dönülür."""


class LLMProvider(Protocol):
    name: str
    model: str | None

    def complete(self, system: str, user_content: str) -> str: ...


class AnthropicProvider:
    """Claude via the official ``anthropic`` SDK (``client.messages.create``). / Resmi SDK ile Claude."""

    name = "anthropic"

    def __init__(self, *, model: str, api_key: str | None = None, timeout: float = 20.0, client: Any = None) -> None:
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self._client = client

    def client(self) -> Any:
        if self._client is None:
            import anthropic

            kwargs: dict[str, Any] = {"timeout": self.timeout, "max_retries": 0}  # bounded by the 20 s budget
            if self.api_key:
                kwargs["api_key"] = self.api_key
            self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def complete(self, system: str, user_content: str) -> str:
        import anthropic

        try:
            response = self.client().messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user_content}],
            )
        except anthropic.APIStatusError as exc:
            raise LLMError(f"anthropic API error (HTTP {exc.status_code})") from exc
        except anthropic.APIConnectionError as exc:  # includes APITimeoutError
            raise LLMError("anthropic connection error or timeout") from exc
        except anthropic.AnthropicError as exc:
            raise LLMError(f"anthropic client error: {exc.__class__.__name__}") from exc
        if getattr(response, "stop_reason", None) == "refusal":
            raise LLMError("model declined the request (stop_reason=refusal)")
        text = "".join(block.text for block in response.content if getattr(block, "type", None) == "text").strip()
        if not text:
            raise LLMError("empty response")
        return text


class OpenAICompatibleProvider:
    """Any OpenAI-compatible ``/chat/completions`` endpoint (e.g. a local model server)."""

    name = "openai_compatible"

    def __init__(self, *, base_url: str, model: str, api_key: str | None = None, timeout: float = 20.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.transport = transport

    def complete(self, system: str, user_content: str) -> str:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        body = {"model": self.model, "max_tokens": MAX_TOKENS,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_content}]}
        try:
            with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
                response = client.post(f"{self.base_url}/chat/completions", json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise LLMError(f"openai-compatible transport error: {exc.__class__.__name__}") from exc
        if response.status_code >= 400:
            raise LLMError(f"openai-compatible endpoint returned HTTP {response.status_code}")
        try:
            text = str(response.json()["choices"][0]["message"]["content"] or "").strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("unexpected response shape") from exc
        if not text:
            raise LLMError("empty response")
        return text


def build_provider(settings: Settings) -> LLMProvider | None:
    """Provider from settings; ``None`` for ``none`` or incomplete configuration. / Ayarlardan sağlayıcı."""
    provider = settings.fraud_llm_provider
    if provider == "anthropic":
        return AnthropicProvider(model=settings.fraud_llm_model, api_key=settings.anthropic_api_key,
                                 timeout=settings.fraud_llm_timeout_seconds)
    if provider == "openai_compatible":
        if not settings.fraud_llm_base_url:
            log.warning("fraud_llm_base_url_missing")
            return None
        return OpenAICompatibleProvider(base_url=settings.fraud_llm_base_url, model=settings.fraud_llm_model,
                                        api_key=settings.fraud_llm_api_key, timeout=settings.fraud_llm_timeout_seconds)
    return None


# ------------------------------------------------------------------------------------- payload
def _looks_like_uuid(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def scrub(value: Any) -> Any:
    """Drop identifier/PII keys and UUID values recursively. / Kimlik/KVKK alanlarını ayıklar."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if not _PII_KEY.search(str(k)) and not _looks_like_uuid(v)}
    if isinstance(value, list):
        return [scrub(v) for v in value if not _looks_like_uuid(v)]
    return value


def build_llm_payload(assessment: Any, alert: Any | None, thresholds: dict[str, Any]) -> dict[str, Any]:
    """Non-PII description of an assessment for the LLM (and the template). / LLM için kişisel olmayan özet."""
    hits = [{"rule": h["rule"], "score": h["score"], "description": h["description"],
             "description_tr": h.get("description_tr"), "details": h.get("details", {})}
            for h in assessment.rule_hits]
    payload = {
        "context": "FinFlow educational banking simulation; model trained on synthetic data; no real money.",
        "payment_type": assessment.payment_type,
        "amount": format_amount(Decimal(assessment.amount), assessment.currency),
        "currency": assessment.currency,
        "risk_score": assessment.score,
        "risk_level": assessment.risk_level,
        "decision": assessment.decision,
        "alert_status": alert.status if alert is not None else None,
        "anomaly_score": assessment.anomaly_score,
        "anomaly_points": assessment.anomaly_points,
        "model_version": assessment.model_version,
        "features": {k: round(float(v), 4) for k, v in (assessment.features or {}).items()},
        "rule_hits": hits,
        "level_thresholds": {k: thresholds[k] for k in ("medium_threshold", "high_threshold", "critical_threshold")},
    }
    return scrub(payload)


# ----------------------------------------------------------------------------------- generator
def _split(text: str) -> tuple[str, str | None]:
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.strip() == SEPARATOR:
            return "\n".join(lines[:i]).strip(), "\n".join(lines[i + 1:]).strip() or None
    return text.strip(), None


class ExplanationGenerator:
    """Produces ``llm_explanation`` dicts (``source`` = ``llm`` | ``template``). / Açıklama üretici."""

    def __init__(self, provider: LLMProvider | None) -> None:
        self.provider = provider

    def _result(self, *, source: str, text: str, fallback_reason: str | None = None) -> dict[str, Any]:
        text_en, text_tr = _split(text)
        result: dict[str, Any] = {
            "source": source,
            "provider": self.provider.name if self.provider is not None else "none",
            "model": self.provider.model if (self.provider is not None and source == "llm") else None,
            "text": text,
            "text_en": text_en,
            "text_tr": text_tr,
            "generated_at": datetime.now(UTC).isoformat(),
            "influences_decision": False,
            "educational": True,
        }
        if fallback_reason:
            result["fallback_reason"] = fallback_reason
        return result

    def generate(self, payload: dict[str, Any], *, enabled: bool) -> dict[str, Any]:
        if not enabled:
            return self._result(source="template", text=template_narrative(payload), fallback_reason="llm_disabled")
        if self.provider is None:
            return self._result(source="template", text=template_narrative(payload), fallback_reason="provider_none")
        content = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        try:
            text = self.provider.complete(SYSTEM_PROMPT, content)
        except Exception as exc:
            log.warning("fraud_llm_failed", provider=self.provider.name, error=str(exc)[:200])
            return self._result(source="template", text=template_narrative(payload),
                                fallback_reason=f"llm_error: {exc.__class__.__name__}")
        return self._result(source="llm", text=text[:8000])
