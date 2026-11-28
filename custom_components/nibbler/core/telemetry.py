"""Bounded routing and latency telemetry for the offline harness.

All timings are synthetic or supplied by an injected clock. No network,
Home Assistant or Ollama latency is measured in this phase.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from .models import RouteTelemetry, TelemetrySpan

Clock = Callable[[], int]


class TelemetryClock:
    """Injectable monotonic clock; defaults to the process performance clock."""

    def __init__(self, provider: Clock | None = None, *, synthetic: bool = False) -> None:
        self._provider = provider
        self._value = 0
        if provider is None and not synthetic:
            self._provider = time.perf_counter_ns

    def set(self, value: int) -> None:
        if self._provider is not None:
            raise RuntimeError("cannot set an externally provided clock")
        self._value = value

    def advance(self, nanoseconds: int) -> None:
        if self._provider is not None:
            raise RuntimeError("cannot advance an externally provided clock")
        self._value += nanoseconds

    def now_ns(self) -> int:
        if self._provider is not None:
            return self._provider()
        return self._value


class TelemetryCollector:
    """Collect phase spans and bounded route events for one turn."""

    def __init__(self, clock: TelemetryClock | None = None) -> None:
        self.clock = clock or TelemetryClock()
        self._spans: list[TelemetrySpan] = []
        self._events: list[str] = []

    @contextmanager
    def span(self, name: str) -> Iterator[None]:
        started = self.clock.now_ns()
        try:
            yield
        finally:
            self._spans.append(
                TelemetrySpan(name=name, started_ns=started, ended_ns=self.clock.now_ns())
            )

    def event(self, name: str) -> None:
        if len(self._events) < 32:
            self._events.append(name)

    def snapshot(self) -> RouteTelemetry:
        return RouteTelemetry(spans=tuple(self._spans), events=tuple(self._events))

    def reset(self) -> None:
        self._spans.clear()
        self._events.clear()
