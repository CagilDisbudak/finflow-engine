"""OpenTelemetry setup and Kafka header propagation. / OpenTelemetry kurulumu ve Kafka başlık aktarımı."""

from __future__ import annotations

import os
from collections.abc import Iterable
from typing import Any

from opentelemetry import context as otel_context
from opentelemetry import propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

_configured = False


def configure_tracing(service_name: str) -> None:
    """Install a tracer provider; exports via OTLP/HTTP when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set."""
    global _configured
    if _configured:
        return
    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": service_name, "deployment.environment": os.getenv("ENVIRONMENT", "local")}
        )
    )
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")))
    trace.set_tracer_provider(provider)
    _instrument_libraries()
    _configured = True


def _instrument_libraries() -> None:
    """Best-effort auto-instrumentation of optional libraries."""
    for module, cls in (
        ("opentelemetry.instrumentation.httpx", "HTTPXClientInstrumentor"),
        ("opentelemetry.instrumentation.psycopg", "PsycopgInstrumentor"),
    ):
        try:
            mod = __import__(module, fromlist=[cls])
            getattr(mod, cls)().instrument()
        except Exception:  # pragma: no cover - instrumentation is optional
            continue


def instrument_fastapi(app: Any) -> None:
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app, excluded_urls="health,metrics")
    except Exception:  # pragma: no cover
        pass


def instrument_django() -> None:
    try:
        from opentelemetry.instrumentation.django import DjangoInstrumentor

        DjangoInstrumentor().instrument(excluded_urls="health,metrics")
    except Exception:  # pragma: no cover
        pass


def get_tracer(name: str = "finflow") -> trace.Tracer:
    return trace.get_tracer(name)


def inject_headers(headers: list[tuple[str, bytes]] | None = None) -> list[tuple[str, bytes]]:
    """Append W3C trace context headers to Kafka headers."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    result = list(headers or [])
    result += [(k, v.encode()) for k, v in carrier.items()]
    return result


def extract_context(headers: Iterable[tuple[str, bytes | None]] | None) -> otel_context.Context:
    carrier = {k: (v.decode() if isinstance(v, bytes) else (v or "")) for k, v in (headers or [])}
    return propagate.extract(carrier)
