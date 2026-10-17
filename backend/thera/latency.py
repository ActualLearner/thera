"""Structured latency instrumentation for the vertical slice.

The point of ticket 1 is the latency budget, so measurement is first-class: a
single emitter writes one JSON object per line to stderr (and/or a sink),
carrying a `stage` and a `ms` field. Keep this dependency-free and allocation
light — it sits on the hot path.
"""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass, field
from typing import Callable


#: A single structured log line, as a plain dict. Deliberately dict-shaped so
#: tests can assert on fields without depending on a logger implementation.
LogRecord = dict

Sink = Callable[[LogRecord], None]


def _default_sink(record: LogRecord) -> None:
    sys.stderr.write(json.dumps(record, separators=(",", ":"), default=str) + "\n")
    sys.stderr.flush()


def emit_latency(stage: str, ms: float, sink: Sink | None = None, **fields) -> LogRecord:
    """Emit one `{stage, ms, ...}` record. Never raises on sink failure."""
    record: LogRecord = {"stage": stage, "ms": round(float(ms), 3)}
    record.update(fields)
    try:
        (sink or _default_sink)(record)
    except Exception:  # pragma: no cover - logging must never break the pipeline
        pass
    return record


@dataclass
class Stopwatch:
    """Wall-clock timer. Use as a context manager or call `stop()` directly."""

    _start: float = field(default_factory=time.perf_counter)
    elapsed_ms: float = 0.0

    def __enter__(self) -> "Stopwatch":
        self._start = time.perf_counter()
        return self

    def __exit__(self, *exc) -> None:
        self.stop()

    def stop(self) -> float:
        self.elapsed_ms = (time.perf_counter() - self._start) * 1000.0
        return self.elapsed_ms


@dataclass(frozen=True)
class LatencyBreakdown:
    """The numbers this ticket exists to measure.

    `first_action_ms` is `None` when no step ever reached the OSController
    (STT/planner failure, below-threshold confidence, empty sequence): a
    missing measurement is represented as missing, never as a stage proxy.
    """

    stt_ms: float
    planning_ms: float
    first_action_ms: float | None
    total_ms: float

    def as_log_fields(self) -> LogRecord:
        fields = {
            "stt_ms": round(self.stt_ms, 3),
            "planning_ms": round(self.planning_ms, 3),
            "total_ms": round(self.total_ms, 3),
        }
        if self.first_action_ms is not None:
            fields["first_action_ms"] = round(self.first_action_ms, 3)
        return fields
