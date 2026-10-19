"""Executor: single-threaded runner over an ActionSequence.

Runs steps in order against an OSController, collecting StepResults, and stops
on the first failed step. CONTEXT.md describes the eventual behaviour as
"yields to Escalation Engine"; Tier 2 is not built yet (ADR-0001, ticket 1
scope), so a failure is reported to the caller and to an optional
`on_escalation` hook, not repaired. That hook is the milestone-2 seam.

The Executor does not import any concrete OSController; it depends only on the
`OSController` Protocol from contracts.py.
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable

from thera.contracts import ActionSequence, OSController, Step, StepResult


@dataclass(frozen=True)
class ExecutionReport:
    """Everything downstream needs to know about one run.

    `failed_step` is the step that stopped the sequence, or None when the whole
    sequence ran clean. Tier 2 will consume this; ticket 1 only reports it.
    """

    results: list[StepResult]
    succeeded: bool
    failed_step: Step | None
    total_ms: float


#: Fires before each step reaches the controller: (index, step, timestamp).
StepHook = Callable[[int, Step, float], None]

#: Fires once when a step fails and the sequence stops: (index, step, result).
#: This is the Tier-2 escalation seam. Milestone 1's behaviour is record (the
#: ExecutionReport) and report (this hook); no repair happens here. Milestone 2
#: fills the hook with diagnosis/replanning, inspecting `result.reason` to route
#: `no_grounding` to the Vision Gate rather than to Tier-2 repair (ADR-0005).
EscalationHook = Callable[[int, Step, StepResult], None]


class Executor:
    """Runs one ActionSequence at a time.

    `on_step` fires immediately before each step is dispatched. `on_first_dispatch`
    is the subset that fires only for index 0 — that instant is the
    "first-action dispatch" measurement in the latency budget. `on_escalation`
    is the failure seam: it fires once for the step that stops the sequence.
    """

    def __init__(
        self,
        controller: OSController,
        on_first_dispatch: Callable[[float], None] | None = None,
        on_step: StepHook | None = None,
        on_escalation: EscalationHook | None = None,
    ) -> None:
        self._controller = controller
        self._on_first_dispatch = on_first_dispatch
        self._on_step = on_step
        self._on_escalation = on_escalation

    def run(self, sequence: ActionSequence) -> list[StepResult]:
        """Execute steps in order; stop at the first failure."""
        return self.run_with_report(sequence).results

    @contextmanager
    def hooks(
        self,
        on_first_dispatch: Callable[[float], None] | None = None,
        on_step: StepHook | None = None,
        on_escalation: EscalationHook | None = None,
    ):
        """Temporarily layer hooks for one run, restoring them afterwards.

        The Pipeline uses this to observe dispatch order without reaching into
        executor internals. Nested hooks chain rather than replace.
        """
        prev_first, prev_step = self._on_first_dispatch, self._on_step
        prev_escalation = self._on_escalation

        def _first(ts: float) -> None:
            if prev_first is not None:
                prev_first(ts)
            if on_first_dispatch is not None:
                on_first_dispatch(ts)

        def _step(index: int, step: Step, ts: float) -> None:
            if prev_step is not None:
                prev_step(index, step, ts)
            if on_step is not None:
                on_step(index, step, ts)

        def _escalate(index: int, step: Step, result: StepResult) -> None:
            if prev_escalation is not None:
                prev_escalation(index, step, result)
            if on_escalation is not None:
                on_escalation(index, step, result)

        self._on_first_dispatch = _first if (prev_first or on_first_dispatch) else None
        self._on_step = _step if (prev_step or on_step) else None
        self._on_escalation = (
            _escalate if (prev_escalation or on_escalation) else None
        )
        try:
            yield self
        finally:
            self._on_first_dispatch, self._on_step = prev_first, prev_step
            self._on_escalation = prev_escalation

    def run_with_report(self, sequence: ActionSequence) -> ExecutionReport:
        results: list[StepResult] = []
        failed_step: Step | None = None
        started = time.perf_counter()

        for index, step in enumerate(sequence.steps):
            timestamp = time.perf_counter()
            if self._on_step is not None:
                self._on_step(index, step, timestamp)
            if index == 0 and self._on_first_dispatch is not None:
                self._on_first_dispatch(timestamp)

            result = self._controller.execute(step)
            results.append(result)

            if not result.ok:
                failed_step = step
                # Tier 2 is not built yet (ADR-0001, milestone 1): report the
                # failure to the hook instead of repairing it. The report below
                # is the record; the hook is the seam milestone 2 fills.
                if self._on_escalation is not None:
                    self._on_escalation(index, step, result)
                break

        total_ms = (time.perf_counter() - started) * 1000.0
        return ExecutionReport(
            results=results,
            succeeded=failed_step is None,
            failed_step=failed_step,
            total_ms=total_ms,
        )
