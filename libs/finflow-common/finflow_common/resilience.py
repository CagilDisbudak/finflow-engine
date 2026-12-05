"""Circuit breaker and retry with exponential backoff + jitter.

Devre kesici ve üstel geri çekilmeli (jitter'lı) yeniden deneme.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from enum import StrEnum
from typing import TypeVar

from finflow_common.metrics import CIRCUIT_STATE

T = TypeVar("T")


def backoff_delay(attempt: int, base: float = 0.5, cap: float = 30.0, jitter: float = 0.2) -> float:
    """``min(cap, base * 2**attempt)`` ± jitter. ``attempt`` starts at 0."""
    raw = min(cap, base * (2 ** max(attempt, 0)))
    return max(0.0, raw + random.uniform(-jitter * raw, jitter * raw))


def retry(
    fn: Callable[[], T],
    *,
    attempts: int = 3,
    base: float = 0.2,
    cap: float = 5.0,
    retry_on: tuple[type[BaseException], ...] = (Exception,),
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Call ``fn`` up to ``attempts`` times with exponential backoff."""
    last: BaseException | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except retry_on as exc:
            last = exc
            if attempt == attempts - 1:
                break
            sleep(backoff_delay(attempt, base, cap))
    assert last is not None
    raise last


class CircuitState(StrEnum):
    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class CircuitOpenError(Exception):
    """Raised when the circuit is open. / Devre açıkken fırlatılır."""


class CircuitBreaker:
    """Thread-safe circuit breaker.

    * CLOSED: calls pass; ``failure_threshold`` consecutive failures open the circuit.
    * OPEN: calls fail fast for ``recovery_timeout`` seconds.
    * HALF_OPEN: one trial call; success closes, failure re-opens.
    """

    def __init__(
        self,
        name: str,
        *,
        service: str = "finflow",
        failure_threshold: int = 5,
        recovery_timeout: float = 15.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.service = service
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._state = CircuitState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._trial_in_flight = False

    @property
    def state(self) -> CircuitState:
        with self._lock:
            return self._current_state()

    def _current_state(self) -> CircuitState:
        if self._state is CircuitState.OPEN and self._clock() - self._opened_at >= self.recovery_timeout:
            self._state = CircuitState.HALF_OPEN
            self._trial_in_flight = False
        return self._state

    def before_call(self) -> None:
        with self._lock:
            state = self._current_state()
            if state is CircuitState.OPEN:
                raise CircuitOpenError(f"Circuit {self.name} is open")
            if state is CircuitState.HALF_OPEN:
                if self._trial_in_flight:
                    raise CircuitOpenError(f"Circuit {self.name} is half-open (trial in flight)")
                self._trial_in_flight = True

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._state = CircuitState.CLOSED
            self._trial_in_flight = False
        CIRCUIT_STATE.labels(self.service, self.name).set(0)

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._state is CircuitState.HALF_OPEN or self._failures >= self.failure_threshold:
                self._state = CircuitState.OPEN
                self._opened_at = self._clock()
                self._trial_in_flight = False
                CIRCUIT_STATE.labels(self.service, self.name).set(1)

    def call(self, fn: Callable[[], T]) -> T:
        self.before_call()
        try:
            result = fn()
        except Exception:
            self.record_failure()
            raise
        self.record_success()
        return result

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {"name": self.name, "state": str(self._current_state()), "failures": self._failures}
