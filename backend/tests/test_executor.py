"""Executor: runs an ActionSequence step-by-step against an OSController.

The seam under test is the OSController boundary — a fake records the steps it
was asked to run and returns canned StepResults. Nothing here touches the OS.
"""

from __future__ import annotations

from thera.contracts import ActionSequence, Step, StepResult
from thera.execution.executor import Executor


class RecordingController:
    """Fake OSController. Records every step, replays canned results."""

    def __init__(self, results: list[StepResult] | None = None) -> None:
        self.seen: list[Step] = []
        self._results = results or []

    def execute(self, step: Step) -> StepResult:
        self.seen.append(step)
        index = len(self.seen) - 1
        if index < len(self._results):
            return self._results[index]
        return StepResult(step=step, exit_code=0)


def _seq(*steps: Step, confidence: float = 1.0) -> ActionSequence:
    return ActionSequence(steps=list(steps), confidence=confidence)


def test_executor_runs_steps_in_order():
    controller = RecordingController()
    first = Step("xdg-open", {"target": "https://youtube.com"})
    second = Step("bash", {"command": "echo hi"})
    executor = Executor(controller)

    results = executor.run(_seq(first, second))

    assert controller.seen == [first, second]
    assert [r.step for r in results] == [first, second]
    assert all(r.ok for r in results)


def test_executor_stops_on_first_failure():
    failing = Step("xdg-open", {"target": "https://nope.invalid"})
    never = Step("bash", {"command": "echo unreachable"})
    controller = RecordingController(
        results=[
            StepResult(step=failing, exit_code=1, stderr="boom"),
            StepResult(step=never, exit_code=0),
        ]
    )
    executor = Executor(controller)

    results = executor.run(_seq(failing, never))

    assert controller.seen == [failing]
    assert len(results) == 1
    assert results[0].exit_code == 1


def test_executor_stops_on_grounding_failure_reason():
    stuck = Step("gui_click", {"target": "Save"})
    never = Step("bash", {"command": "echo unreachable"})
    controller = RecordingController(
        results=[
            StepResult(step=stuck, exit_code=0, reason="no_grounding"),
            StepResult(step=never, exit_code=0),
        ]
    )
    executor = Executor(controller)

    results = executor.run(_seq(stuck, never))

    assert controller.seen == [stuck]
    assert len(results) == 1
    assert results[0].reason == "no_grounding"
    assert not results[0].ok


def test_executor_reports_failure_summary():
    failing = Step("xdg-open", {"target": "https://nope.invalid"})
    passing = Step("bash", {"command": "echo ok"})
    controller = RecordingController(
        results=[
            StepResult(step=passing, exit_code=0),
            StepResult(step=failing, exit_code=127, stderr="not found"),
        ]
    )
    executor = Executor(controller)

    report = executor.run_with_report(_seq(passing, failing, Step("bash", {"command": "x"})))

    assert report.succeeded is False
    assert report.failed_step is failing
    assert report.results[-1].exit_code == 127


def test_executor_success_report_on_empty_sequence():
    controller = RecordingController()
    executor = Executor(controller)

    report = executor.run_with_report(_seq())

    assert report.succeeded is True
    assert report.failed_step is None
    assert report.results == []


def test_executor_emits_first_dispatch_latency_hook():
    """The executor must expose when the first step hit the OSController —
    that timestamp is the 'first-action dispatch' half of the latency budget."""
    controller = RecordingController()
    timestamps: list[float] = []
    executor = Executor(controller, on_first_dispatch=timestamps.append)

    executor.run(_seq(Step("xdg-open", {"target": "https://a"}), Step("bash", {"command": "true"})))

    assert len(timestamps) == 1


def test_on_step_hook_reports_every_dispatched_step_in_order():
    controller = RecordingController()
    seen: list[int] = []
    executor = Executor(controller, on_step=lambda index, step, ts: seen.append(index))

    executor.run(
        _seq(
            Step("xdg-open", {"target": "https://a"}),
            Step("bash", {"command": "true"}),
        )
    )

    assert seen == [0, 1]


def test_on_step_hook_fires_before_dispatch():
    """The hook timestamp must precede the controller seeing the step."""
    order: list[str] = []

    class OrderingController:
        def execute(self, step: Step) -> StepResult:
            order.append("controller")
            return StepResult(step=step, exit_code=0)

    executor = Executor(OrderingController(), on_step=lambda i, s, ts: order.append("hook"))

    executor.run(_seq(Step("bash", {"command": "true"})))

    assert order == ["hook", "controller"]


def test_hooks_context_manager_restores_previous_hooks():
    controller = RecordingController()
    calls: list[str] = []
    executor = Executor(controller, on_step=lambda i, s, ts: calls.append("outer"))

    with executor.hooks(on_step=lambda i, s, ts: calls.append("inner")):
        executor.run(_seq(Step("bash", {"command": "true"})))
    executor.run(_seq(Step("bash", {"command": "true"})))

    assert calls == ["outer", "inner", "outer"]


def test_failure_hook_still_reports_the_failing_step_index():
    passing = Step("bash", {"command": "true"})
    failing = Step("xdg-open", {"target": "https://nope"})
    controller = RecordingController(
        results=[
            StepResult(step=passing, exit_code=0),
            StepResult(step=failing, exit_code=1),
        ]
    )
    seen: list[int] = []
    executor = Executor(controller, on_step=lambda i, s, ts: seen.append(i))

    executor.run(_seq(passing, failing))

    assert seen == [0, 1]


# --------------------------------------------------------------------------
# Escalation seam for Tier 2 (milestone 2)
# --------------------------------------------------------------------------


def test_escalation_hook_fires_once_with_the_failing_step_and_result():
    """Milestone 1 reports; milestone 2 will fill this hook with repair."""
    failing = Step("xdg-open", {"target": "https://nope.invalid"})
    failure = StepResult(step=failing, exit_code=127, stderr="not found")
    controller = RecordingController(results=[failure, StepResult(step=Step("bash", {"command": "x"}), exit_code=0)])
    calls: list[tuple[int, Step, StepResult]] = []
    executor = Executor(controller, on_escalation=lambda i, s, r: calls.append((i, s, r)))

    executor.run(_seq(failing, Step("bash", {"command": "echo unreachable"})))

    assert calls == [(0, failing, failure)]


def test_escalation_hook_does_not_fire_on_success():
    controller = RecordingController()
    calls: list[tuple[int, Step, StepResult]] = []
    executor = Executor(controller, on_escalation=lambda i, s, r: calls.append((i, s, r)))

    executor.run(_seq(Step("bash", {"command": "true"})))

    assert calls == []


def test_escalation_hook_does_not_fire_on_an_empty_sequence():
    controller = RecordingController()
    calls: list[tuple[int, Step, StepResult]] = []
    executor = Executor(controller, on_escalation=lambda i, s, r: calls.append((i, s, r)))

    executor.run(_seq())

    assert calls == []


def test_escalation_hook_fires_for_grounding_failures_too():
    """`no_grounding` is also a stopping failure; the hook decides its route.

    ADR-0005 sends a miss to the Vision Gate rather than Tier-2 repair, so the
    seam must receive the result (including `reason`) and leave the decision to
    the milestone-2 implementation.
    """
    stuck = Step("gui_click", {"target": "Save"})
    failure = StepResult(step=stuck, exit_code=0, reason="no_grounding")
    controller = RecordingController(results=[failure])
    calls: list[tuple[int, Step, StepResult]] = []
    executor = Executor(controller, on_escalation=lambda i, s, r: calls.append((i, s, r)))

    executor.run(_seq(stuck))

    assert calls == [(0, stuck, failure)]
    assert calls[0][2].reason == "no_grounding"


def test_hooks_context_manager_layers_escalation_hooks():
    failing = Step("xdg-open", {"target": "https://nope"})

    class AlwaysFailingController:
        def execute(self, step: Step) -> StepResult:
            return StepResult(step=step, exit_code=1, stderr="boom")

    calls: list[str] = []
    executor = Executor(
        AlwaysFailingController(), on_escalation=lambda i, s, r: calls.append("outer")
    )

    with executor.hooks(on_escalation=lambda i, s, r: calls.append("inner")):
        executor.run(_seq(failing))
    executor.run(_seq(failing))

    assert calls == ["outer", "inner", "outer"]
