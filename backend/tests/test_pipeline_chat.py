"""Pipeline -> chat log wiring (ticket 15).

The chat surface shows every transcript, the agent's plan, every completed
action, and the turn verdict. These tests pin the emission order and that no
path can fabricate a transcript/action it did not receive.
"""

from __future__ import annotations

from typing import Any

from thera.audio.endpointing import EndpointReason, SpeechChunk
from thera.chatlog import (
    ActionRecord,
    ChatLog,
    PlanRecord,
    RecordKind,
    TranscriptRecord,
    VerdictRecord,
)
from thera.contracts import ActionSequence, Step, StepResult
from thera.execution.abort import AbortToken
from thera.execution.executor import Executor
from thera.execution.pipeline import Pipeline
from thera.interrupts.barge_in import Abort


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

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        return self.sequence


class FailingPlanner:
    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        raise RuntimeError("classifier down")


class AbortingController:
    """Completes the dispatched step, then trips the shared abort latch."""

    def __init__(self, token: AbortToken) -> None:
        self._token = token

    def execute(self, step: Step) -> StepResult:
        self._token.request()
        return StepResult(step=step, exit_code=0)


class StubBargeIn:
    """Minimal barge-in lifecycle: every execution reports one Abort."""

    def __init__(self, token: AbortToken, decision: Abort) -> None:
        self.abort_token = token
        self._decision = decision

    def observe(self, transcript: str):  # pragma: no cover - not driven here
        raise AssertionError("no barge-in utterance in this test")

    def execution_started(self) -> None:
        self.abort_token.reset()

    def execution_completed(self) -> Abort:
        return self._decision


class RecordingController:
    def __init__(self, results: list[StepResult] | None = None) -> None:
        self._results = results or []

    def execute(self, step: Step) -> StepResult:
        index = len(self._results)
        if index:
            return self._results.pop(0)
        return StepResult(step=step, exit_code=0)


def _pipeline(
    transcript: str,
    sequence: ActionSequence,
    controller: RecordingController | None = None,
    *,
    chat: ChatLog | None = None,
    min_confidence: float | None = None,
) -> tuple[Pipeline, ChatLog]:
    log = chat if chat is not None else ChatLog()
    kwargs: dict[str, Any] = (
        {"min_confidence": min_confidence} if min_confidence is not None else {}
    )
    pipeline = Pipeline(
        stt=FakeSTT(transcript),
        planner=StubPlanner(sequence),
        executor=Executor(controller or RecordingController()),
        chat=log,
        **kwargs,
    )
    return pipeline, log


def _kinds(log: ChatLog) -> list[RecordKind]:
    return [record.kind for record in log.records]


def test_successful_turn_records_transcript_plan_every_action_and_verdict():
    steps = [
        Step("xdg-open", {"target": "https://youtube.com"}),
        Step("bash", {"cmd": "echo done"}),
    ]
    sequence = ActionSequence(steps=steps, confidence=0.93, rationale="open it")
    pipeline, log = _pipeline("open youtube", sequence)

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [
        RecordKind.TRANSCRIPT,
        RecordKind.PLAN,
        RecordKind.ACTION,
        RecordKind.ACTION,
        RecordKind.VERDICT,
    ]
    transcript, plan, first, second, verdict = log.records
    assert isinstance(transcript, TranscriptRecord)
    assert transcript.text == "open youtube"
    assert isinstance(plan, PlanRecord)
    assert plan.rationale == "open it"
    assert plan.confidence == 0.93
    assert plan.steps == tuple(steps)
    assert isinstance(first, ActionRecord)
    assert (first.step_index, first.step_total) == (1, 2)
    assert first.step == steps[0]
    assert first.ok is True
    assert isinstance(second, ActionRecord)
    assert (second.step_index, second.step_total) == (2, 2)
    assert second.step == steps[1]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is True


def test_records_are_addressable_and_ordered_for_a_correction_surface():
    pipeline, log = _pipeline(
        "open youtube",
        ActionSequence(
            steps=[Step("xdg-open", {"target": "https://youtube.com"})],
            rationale="open it",
        ),
    )

    pipeline.handle_utterance(b"pcm")

    ids = [record.id for record in log.records]
    assert len(ids) == len(set(ids)), "every record id must be unique"
    for record in log.records:
        assert log.by_id(record.id) is record
        assert record.timestamp > 0
    timestamps = [record.timestamp for record in log.records]
    assert timestamps == sorted(timestamps)


def test_a_failed_action_is_recorded_with_its_exit_code_and_verdict_detail():
    step = Step("bash", {"cmd": "false"})
    failure = StepResult(step=step, exit_code=3, stderr="", reason=None)
    pipeline, log = _pipeline(
        "do the thing",
        ActionSequence(steps=[step]),
        RecordingController([failure]),
    )

    pipeline.handle_utterance(b"pcm")

    action = next(r for r in log.records if r.kind is RecordKind.ACTION)
    assert action.ok is False
    assert action.exit_code == 3
    verdict = log.records[-1]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is False
    # The same honest fallback the HUD log gets: tool + exit, never a blank.
    assert verdict.detail == "bash failed (exit 3)"


def test_stt_failure_records_a_verdict_and_no_fabricated_transcript():
    log = ChatLog()
    pipeline = Pipeline(
        stt=FailingSTT(RuntimeError("STT transport down")),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
        chat=log,
    )

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [RecordKind.VERDICT]
    verdict = log.records[0]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is False
    assert verdict.detail == "STT transport down"


def test_blank_transcript_records_no_transcript_and_no_plan():
    pipeline, log = _pipeline("", ActionSequence(steps=[Step("xdg-open", {})]))

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [RecordKind.VERDICT]
    verdict = log.records[0]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is False
    assert "no committed transcript" in (verdict.detail or "")


def test_blank_typed_transcript_records_the_verdict_too():
    """The typed/queued path (`handle_transcript`) closes with a verdict,
    exactly like the audio path — no branch of the pipeline ends silently."""

    pipeline, log = _pipeline("", ActionSequence(steps=[Step("xdg-open", {})]))

    result = pipeline.handle_transcript("   ")

    assert result.succeeded is False
    assert _kinds(log) == [RecordKind.VERDICT]
    verdict = log.records[0]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is False
    assert "no committed transcript" in (verdict.detail or "")


def test_planner_failure_keeps_the_transcript_then_records_the_verdict():
    log = ChatLog()
    pipeline = Pipeline(
        stt=FakeSTT("open youtube"),
        planner=FailingPlanner(),
        executor=Executor(RecordingController()),
        chat=log,
    )

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [RecordKind.TRANSCRIPT, RecordKind.VERDICT]
    assert isinstance(log.records[0], TranscriptRecord)
    assert log.records[0].text == "open youtube"
    assert log.records[1].detail == "classifier down"


def test_low_confidence_records_the_agent_response_but_no_action():
    pipeline, log = _pipeline(
        "maybe open x",
        ActionSequence(
            steps=[Step("xdg-open", {"target": "https://x"})],
            confidence=0.42,
            rationale="a guess",
        ),
        min_confidence=0.7,
    )

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [
        RecordKind.TRANSCRIPT,
        RecordKind.PLAN,
        RecordKind.VERDICT,
    ]
    verdict = log.records[-1]
    assert verdict.succeeded is False
    assert "confidence" in (verdict.detail or "")


def test_an_empty_sequence_still_records_the_plan_and_a_verdict():
    pipeline, log = _pipeline("do nothing", ActionSequence(steps=[]))

    pipeline.handle_utterance(b"pcm")

    assert _kinds(log) == [
        RecordKind.TRANSCRIPT,
        RecordKind.PLAN,
        RecordKind.VERDICT,
    ]
    assert log.records[-1].succeeded is True


def test_an_aborted_turn_records_its_completed_action_and_a_false_verdict():
    step = Step("bash", {"cmd": "sleep 10"})
    token = AbortToken()
    log = ChatLog()
    pipeline = Pipeline(
        stt=FakeSTT("run the long thing"),
        planner=StubPlanner(
            ActionSequence(steps=[step, Step("bash", {"cmd": "echo never"})])
        ),
        executor=Executor(AbortingController(token), abort_token=token),
        chat=log,
        barge_in=StubBargeIn(token, Abort("stop")),
    )

    result = pipeline.handle_utterance(b"pcm")

    assert result.succeeded is False
    assert _kinds(log) == [
        RecordKind.TRANSCRIPT,
        RecordKind.PLAN,
        RecordKind.ACTION,
        RecordKind.VERDICT,
    ]
    action = log.records[-2]
    assert isinstance(action, ActionRecord)
    assert action.step == step
    verdict = log.records[-1]
    assert isinstance(verdict, VerdictRecord)
    assert verdict.succeeded is False
    assert verdict.detail == "aborted by user"


def test_audio_source_failure_records_a_verdict_without_a_transcript():
    class Source:
        def chunks(self):
            yield SpeechChunk(True, 0.050)
            raise OSError("capture died")

        def audio(self):  # pragma: no cover - must not run
            raise AssertionError("no audio after a failed source")

    log = ChatLog()
    pipeline = Pipeline(
        stt=FakeSTT("unused"),
        planner=StubPlanner(ActionSequence(steps=[])),
        executor=Executor(RecordingController()),
        chat=log,
    )

    result = pipeline.handle_audio_source(Source())

    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.SOURCE_FAILED
    assert _kinds(log) == [RecordKind.VERDICT]
    verdict = log.records[0]
    assert verdict.succeeded is False
    assert "capture died" in (verdict.detail or "")
