"""Worker process bootstrap: runs consumer loops and the outbox relay in threads.

Worker süreci başlatıcı: tüketici döngülerini ve outbox relay'i thread'lerde çalıştırır.
Handles SIGTERM for graceful shutdown. / Zarif kapanış için SIGTERM'i yakalar.
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable

from finflow_common.logging import get_logger

log = get_logger(__name__)


class Worker:
    def __init__(self, name: str) -> None:
        self.name = name
        self.stop_event = threading.Event()
        self._targets: list[tuple[str, Callable[[threading.Event], None]]] = []

    def add(self, name: str, target: Callable[[threading.Event], None]) -> None:
        self._targets.append((name, target))

    def run(self, metrics_port: int | None = None) -> None:
        """Start all loops; exposes Prometheus metrics on ``METRICS_PORT`` (default 9100)."""
        import os

        port = metrics_port if metrics_port is not None else int(os.getenv("METRICS_PORT", "9100"))
        if port:
            try:
                from prometheus_client import start_http_server

                start_http_server(port)
            except OSError as exc:  # pragma: no cover - port busy in local runs
                log.warning("metrics_port_unavailable", port=port, error=str(exc))
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: self.stop_event.set())
        threads = []
        for name, target in self._targets:
            t = threading.Thread(target=self._guard, args=(name, target), name=name, daemon=True)
            t.start()
            threads.append(t)
        log.info("worker_started", worker=self.name, loops=[n for n, _ in self._targets])
        self.stop_event.wait()
        log.info("worker_stopping", worker=self.name)
        for t in threads:
            t.join(timeout=20)
        log.info("worker_stopped", worker=self.name)

    def _guard(self, name: str, target: Callable[[threading.Event], None]) -> None:
        import time

        while not self.stop_event.is_set():
            try:
                target(self.stop_event)
                return
            except Exception as exc:
                log.exception("worker_loop_crashed", loop=name, error=str(exc))
                time.sleep(3)


def consumer_loop(runner_factory: Callable[[], object]) -> Callable[[threading.Event], None]:
    """Adapt a ``KafkaConsumerRunner`` factory to a worker loop sharing the stop event."""

    def _loop(stop_event: threading.Event) -> None:
        runner = runner_factory()
        runner.stop_event = stop_event  # type: ignore[attr-defined]
        runner.run()  # type: ignore[attr-defined]

    return _loop
