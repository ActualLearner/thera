"""Vertical slice orchestration: transcript -> Tier-1 plan -> execution -> HUD.

This is the thinnest path that proves the latency budget. Every dependency is
injected, so the whole slice runs with a fake controller and a stub planner.
"""

from __future__ import annotations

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
) -> tuple[Pipeline, StubPlanner, RecordingController, list[HudEvent]]:
    planner = StubPlanner(sequence)
    controller = controller or RecordingController()
    events: list[HudEvent] = []
    pipeline = Pipeline(
        stt=FakeSTT(transcript),
        planner=planner,
        executor=Executor(controller),
        emit=events.append,
        pc_profile=pc_profile,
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

    def runner(argv, timeout):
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
