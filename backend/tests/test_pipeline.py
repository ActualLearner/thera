"""Vertical slice orchestration: transcript -> Tier-1 plan -> execution -> HUD.

This is the thinnest path that proves the latency budget. Every dependency is
injected, so the whole slice runs with a fake controller and a stub planner.
"""

from __future__ import annotations

import pytest
from typing import Any

from thera.audio.stt import TranscriptEvent
from thera.contracts import ActionSequence, HudEvent, HudState, Step
from thera.execution.executor import Executor
from thera.execution.pipeline import Pipeline, PipelineResult


class FakeSTT:
    def __init__(self, transcript: str) -> None:
        self.transcript = transcript

    def transcribe(self, audio: bytes) -> str:
        return self.transcript


class FailingSTT:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    def transcribe(self, audio: bytes) -> str:
        raise self._exc


class StubPlanner:
    def __init__(self, sequence: ActionSequence) -> None:
        self.sequence = sequence
        self.calls: list[tuple[str, dict | None]] = []

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        self.calls.append((transcript, pc_profile))
        return self.sequence


class RecordingController:
    def __init__(self, results=None) -> None:
        self.seen: list[Step] = []
        self._results = results or []

    def execute(self, step: Step):
        from thera.contracts import StepResult

        self.seen.append(step)
        index = len(self.seen) - 1
        if index < len(self._results):
            return self._results[index]
        return StepResult(step=step, exit_code=0)


def _pipeline(
    transcript: str,
    sequence: ActionSequence,
    controller: RecordingController | None = None,
    pc_profile: dict | None = None,
    min_confidence: float | None = None,
) -> tuple[Pipeline, StubPlanner, RecordingController, list[HudEvent]]:
    planner = StubPlanner(sequence)
    controller = controller or RecordingController()
    events: list[HudEvent] = []
    kwargs: dict[str, Any] = (
        {"min_confidence": min_confidence} if min_confidence is not None else {}
    )
    pipeline = Pipeline(
        stt=FakeSTT(transcript),
        planner=planner,
        executor=Executor(controller),
        emit=events.append,
        pc_profile=pc_profile,
        **kwargs,
    )
    return pipeline, planner, controller, events


def test_pipeline_runs_transcript_through_to_execution():
    target = Step("xdg-open", {"target": "https://youtube.com"})
    pipeline, planner, controller, _ = _pipeline(
        "open youtube", ActionSequence(steps=[target])
    )

    result = pipeline.handle_utterance(b"pcm")

    assert planner.calls == [("open youtube", None)]
    assert controller.seen == [target]
    assert result.succeeded is True
    assert result.transcript == "open youtube"


def test_stt_failure_is_reported_as_stopped_result():
    """STT errors must not escape the boundary — same contract as planner errors."""
    events: list[HudEvent] = []
    pipeline = Pipeline(
        stt=FailingSTT(RuntimeError("STT transport down")),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
        emit=events.append,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert result.error == "STT transport down"
    assert result.results == []
    assert [e.state for e in events] == [HudState.STOPPED]
    assert events[-1].detail == "STT transport down"


def test_blank_transcript_stops_before_planning():
    """Silence / a partial-only stream must never reach the planner.

    The Tier-1 prompt permits a best-guess action for ambiguous input, so an
    empty transcript could otherwise trigger an OS action on pure noise.
    """

    pipeline, planner, controller, events = _pipeline(
        "", ActionSequence(steps=[Step("xdg-open", {"target": "https://x"})])
    )

    result = pipeline.handle_utterance(b"pcm")

    assert planner.calls == [], "planner must not see a blank transcript"
    assert controller.seen == []
    assert result.succeeded is False
    assert result.error is not None
    assert result.latency.first_action_ms is None
    assert [e.state for e in events] == [HudState.STOPPED]


def test_low_confidence_sequence_is_not_dispatched():
    """An explicitly low-confidence guess must not reach the OS.

    Until Tier 2 exists, below-threshold confidence stops the utterance.
    """
    steps = [Step("xdg-open", {"target": "https://x"})]
    seq = ActionSequence(steps=steps, confidence=0.42)
    pipeline, _, controller, events = _pipeline("maybe open x", seq, min_confidence=0.70)

    result = pipeline.handle_utterance(b"pcm")

    assert controller.seen == []
    assert result.succeeded is False
    assert result.latency.first_action_ms is None
    assert events[-1].state is HudState.STOPPED
    assert "confidence" in events[-1].detail


def test_at_threshold_confidence_sequence_is_dispatched():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://x"})], confidence=0.70)
    pipeline, _, controller, _ = _pipeline("open x", seq, min_confidence=0.70)

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is True
    assert len(controller.seen) == 1


def test_planner_failure_reports_no_first_action():
    """A planner failure never dispatched a step — latency must say so."""

    class FailingPlanner:
        def plan(self, transcript, pc_profile=None):
            raise RuntimeError("classifier down")

    events: list[HudEvent] = []
    logs: list[dict] = []
    pipeline = Pipeline(
        stt=FakeSTT("open youtube"),
        planner=FailingPlanner(),
        executor=Executor(RecordingController()),
        emit=events.append,
        log=logs.append,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert result.latency.first_action_ms is None
    assert "first_action" not in {entry["stage"] for entry in logs}
    assert events[-1].state is HudState.STOPPED


def test_stt_failure_reports_no_first_action():
    """No dispatch on an STT failure — no first_action may be fabricated."""
    logs: list[dict] = []
    pipeline = Pipeline(
        stt=FailingSTT(RuntimeError("STT transport down")),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
        log=logs.append,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.latency.first_action_ms is None
    assert "first_action" not in {entry["stage"] for entry in logs}


def test_empty_sequence_reports_no_first_action():
    pipeline, _, _, _ = _pipeline("do nothing", ActionSequence(steps=[]))

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is True
    assert result.latency.first_action_ms is None


def test_failure_detail_falls_back_when_stderr_is_empty():
    from thera.contracts import StepResult

    step = Step("xdg-open", {"target": "https://x"})
    controller = RecordingController(
        results=[StepResult(step=step, exit_code=3, stderr="")]
    )
    pipeline, _, _, events = _pipeline(
        "open x", ActionSequence(steps=[step]), controller=controller
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    stopped = [e for e in events if e.state == HudState.STOPPED]
    assert stopped, "expected a STOPPED event"
    assert stopped[-1].detail == "xdg-open failed (exit 3)"


def test_pipeline_passes_pc_profile_to_planner():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://x"})])
    pipeline, planner, _, _ = _pipeline(
        "open youtube", seq, pc_profile={"desktop_apps": ["firefox"]}
    )

    pipeline.handle_utterance(b"pcm")

    assert planner.calls[0][1] == {"desktop_apps": ["firefox"]}


def test_pipeline_emits_listening_then_executing_then_done():
    steps = [
        Step("xdg-open", {"target": "https://youtube.com"}),
        Step("bash", {"command": "echo done"}),
    ]
    pipeline, _, _, events = _pipeline("open youtube", ActionSequence(steps=steps))

    pipeline.handle_utterance(b"pcm")

    states = [e.state for e in events]
    assert states[0] is HudState.LISTENING
    assert HudState.EXECUTING in states
    assert states[-1] is HudState.DONE


def test_pipeline_hud_executing_events_carry_step_progress():
    steps = [
        Step("xdg-open", {"target": "https://youtube.com"}),
        Step("bash", {"command": "echo done"}),
    ]
    pipeline, _, _, events = _pipeline("open youtube", ActionSequence(steps=steps))

    pipeline.handle_utterance(b"pcm")

    executing = [e for e in events if e.state is HudState.EXECUTING]
    assert [e.step_index for e in executing] == [1, 2]
    assert all(e.step_total == 2 for e in executing)


def test_pipeline_emits_stopped_on_failure_and_reports_it():
    from thera.contracts import StepResult

    failing = Step("xdg-open", {"target": "https://nope.invalid"})
    controller = RecordingController(
        results=[StepResult(step=failing, exit_code=127, stderr="not found")]
    )
    pipeline, _, _, events = _pipeline(
        "open nope", ActionSequence(steps=[failing]), controller=controller
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert events[-1].state is HudState.STOPPED
    assert HudState.DONE not in [e.state for e in events]


def test_pipeline_reports_latency_breakdown():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://youtube.com"})])
    pipeline, _, _, _ = _pipeline("open youtube", seq)

    result = pipeline.handle_utterance(b"pcm")

    assert isinstance(result, PipelineResult)
    assert result.latency.stt_ms >= 0.0
    assert result.latency.planning_ms >= 0.0
    assert result.latency.first_action_ms >= 0.0
    assert result.latency.total_ms >= result.latency.first_action_ms


def test_pipeline_emits_structured_latency_log():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://youtube.com"})])
    logs: list[dict] = []
    events: list[HudEvent] = []
    pipeline = Pipeline(
        stt=FakeSTT("open youtube"),
        planner=StubPlanner(seq),
        executor=Executor(RecordingController()),
        emit=events.append,
        log=logs.append,
    )

    pipeline.handle_utterance(b"pcm")

    stages = {entry["stage"] for entry in logs}
    assert {"stt", "tier1_planning", "first_action"}.issubset(stages)
    assert all("ms" in entry for entry in logs)


def test_pipeline_records_transcript_on_listening_event():
    seq = ActionSequence(steps=[Step("xdg-open", {"target": "https://x"})])
    pipeline, _, _, events = _pipeline("open youtube", seq)

    pipeline.handle_utterance(b"pcm")

    assert events[0].transcript == "open youtube"


def test_pipeline_wires_real_linux_controller_with_injected_runner():
    """The slice end to end with a real LinuxController and a fake subprocess.

    Proves the pieces compose: transcript -> stub plan -> xdg-open dispatch,
    with no window ever opened and no network touched.
    """

    class Completed:
        returncode = 0
        stdout = ""
        stderr = ""

    calls: list[list[str]] = []

    def runner(argv, timeout, env=None):
        calls.append(argv)
        return Completed()

    from thera.execution.linux import LinuxController

    controller = LinuxController(runner=runner)
    seq = ActionSequence(
        steps=[
            Step("xdg-open", {"target": "https://youtube.com"}),
            Step("xdg-open", {"target": "https://music.youtube.com"}),
        ]
    )
    pipeline, _, _, events = _pipeline("open youtube then music", seq, controller=controller)

    result = pipeline.handle_utterance(b"pcm")

    assert calls == [
        ["xdg-open", "https://youtube.com"],
        ["xdg-open", "https://music.youtube.com"],
    ]
    assert result.succeeded is True
    assert events[-1].state is HudState.DONE


def test_pipeline_reports_a_nul_bash_step_instead_of_raising():
    """A NUL cannot reach exec(2); it must stop the pipeline, not escape it.

    Regression for the review finding: before the policy/_invoke guards, a
    `bash` step containing NUL raised ValueError through the Executor into
    `Pipeline.handle_utterance`, which has no execution-phase try/except.
    """
    from thera.execution.linux import LinuxController

    events: list[HudEvent] = []
    sequence = ActionSequence(steps=[Step("bash", {"command": "echo hi\x00"})])
    pipeline = Pipeline(
        stt=FakeSTT("echo"),
        planner=StubPlanner(sequence),
        executor=Executor(LinuxController()),  # real runner; denied before spawn
        emit=events.append,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert result.results[0].reason == "denied_by_policy"
    assert events[-1].state == HudState.STOPPED


# --------------------------------------------------------------------------
# Ticket 27: reconfigure — swap a live STT/planner client for the NEXT turn
# --------------------------------------------------------------------------


def test_reconfigure_swaps_the_planner_for_the_next_turn_not_the_in_flight_one():
    """A client installed while a turn is still executing does not touch that
    turn (deliberate next-turn semantics); the following turn uses it."""
    events: list[HudEvent] = []
    old_sequence = ActionSequence(steps=[Step("xdg-open", {"target": "https://old"})])
    new_sequence = ActionSequence(steps=[Step("xdg-open", {"target": "https://new"})])
    next_planner = StubPlanner(new_sequence)
    holder: dict[str, Any] = {}

    class MidTurnSwapPlanner:
        """Answers with the old sequence — and swaps the planner in transit."""

        def __init__(self) -> None:
            self.calls = 0

        def plan(self, transcript: str, pc_profile: dict | None = None):
            self.calls += 1
            holder["pipeline"].reconfigure(planner=next_planner)
            return old_sequence

    swap_planner = MidTurnSwapPlanner()
    pipeline = Pipeline(
        stt=FakeSTT("open old"),
        planner=swap_planner,
        executor=Executor(RecordingController()),
        emit=events.append,
    )
    holder["pipeline"] = pipeline

    first = pipeline.handle_utterance(b"pcm")

    # The in-flight turn dispatched what the OLD client read — the swap did
    # not rewrite it mid-request.
    assert first.succeeded is True
    assert first.sequence.steps == old_sequence.steps
    assert swap_planner.calls == 1
    assert next_planner.calls == [], "a mid-request swap must wait for the next turn"

    second = pipeline.handle_utterance(b"pcm")

    assert second.sequence.steps == new_sequence.steps
    assert next_planner.calls == [("open old", None)]


def test_reconfigure_leaves_the_other_collaborator_unchanged():
    old_stt = FakeSTT("open old")
    replacement_stt = FakeSTT("open new")
    pipeline = Pipeline(
        stt=old_stt,
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
    )
    original_planner = pipeline._planner  # noqa: SLF001

    pipeline.reconfigure(stt=replacement_stt)

    assert pipeline._stt is replacement_stt  # noqa: SLF001
    assert pipeline._planner is original_planner  # noqa: SLF001


def test_reconfigure_with_no_arguments_changes_nothing():
    pipeline = Pipeline(
        stt=FakeSTT("open old"),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
    )
    before_stt = pipeline._stt  # noqa: SLF001
    before_planner = pipeline._planner  # noqa: SLF001

    pipeline.reconfigure()

    assert pipeline._stt is before_stt  # noqa: SLF001
    assert pipeline._planner is before_planner  # noqa: SLF001


def test_reconfigure_validates_the_shape_like_the_constructor():
    pipeline = Pipeline(
        stt=FakeSTT("open old"),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
    )
    before_stt = pipeline._stt  # noqa: SLF001
    before_planner = pipeline._planner  # noqa: SLF001

    with pytest.raises(ValueError):
        pipeline.reconfigure(stt=object())  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        pipeline.reconfigure(planner=object())  # type: ignore[arg-type]

    # A wrong shape swapped nothing.
    assert pipeline._stt is before_stt  # noqa: SLF001
    assert pipeline._planner is before_planner  # noqa: SLF001
