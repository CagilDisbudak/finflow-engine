"""Structured JSON logging with correlation and trace ids. / Yapılandırılmış JSON loglama."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

import structlog

from finflow_common.context import correlation_id_var
from finflow_common.masking import mask_mapping

_configured = False


def _add_context(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    cid = correlation_id_var.get()
    if cid and "correlation_id" not in event_dict:
        event_dict["correlation_id"] = cid
    try:  # trace correlation, optional
        from opentelemetry import trace

        span = trace.get_current_span()
        ctx = span.get_span_context()
        if ctx and ctx.is_valid:
            event_dict.setdefault("trace_id", format(ctx.trace_id, "032x"))
            event_dict.setdefault("span_id", format(ctx.span_id, "016x"))
    except Exception:  # pragma: no cover - tracing must never break logging
        pass
    return event_dict


def _mask(_: Any, __: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    return mask_mapping(event_dict)  # type: ignore[no-any-return]


def configure_logging(service: str, level: str | None = None, json_logs: bool | None = None) -> None:
    """Configure structlog + stdlib logging once per process."""
    global _configured
    if _configured:
        return
    level_name = (level or os.getenv("LOG_LEVEL", "INFO")).upper()
    use_json = json_logs if json_logs is not None else os.getenv("LOG_FORMAT", "json") == "json"

    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_context,
        _mask,
    ]
    renderer: Any = structlog.processors.JSONRenderer() if use_json else structlog.dev.ConsoleRenderer()
    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[structlog.stdlib.ProcessorFormatter.remove_processors_meta, renderer],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level_name)
    for noisy in ("uvicorn.access", "kafka", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel("WARNING")
    structlog.contextvars.bind_contextvars(service=service)
    _configured = True


def get_logger(name: str | None = None) -> Any:
    return structlog.get_logger(name)
