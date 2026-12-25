"""Endpointing: local VAD floor + hosted classifier accelerator (ticket 09).

Design under test (settled 2026-10-14):

* the local VAD is the **hard endpoint**: ~400ms of accumulated silence fires
  unconditionally, and nothing on the classifier path can delay it;
* the hosted classifier is a **timing accelerator**: when the latest partial
  transcript is complete *and* the VAD has already accumulated ~350ms of
  silence, the endpoint fires early; a not-complete / degraded / dead
  classifier never accelerates and never suppresses the floor;
* the classifier can never fire the endpoint by itself — evidence without VAD
  silence is inert;
* an audio source that ends or fails still produces a hard endpoint.

Everything is hermetic: chunks are injected, the clock is a fake, and the
classifier is a local stub. No audio hardware, network, or real time is used.
"""

from __future__ import annotations

import pytest

from thera.audio.endpointing import (
    DEFAULT_ACCELERATOR_SILENCE_S,
    DEFAULT_VAD_FLOOR_S,
    EndpointDecision,
    EndpointingController,
    EndpointReason,
    SilenceVad,
    SpeechChunk,
)


# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeClock:
    """Monotonic seconds, advanced explicitly by a test."""

    def __init__(self, start: float = 1_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, ms: float) -> None:
        self.now += ms / 1000.0


class StubClassifier:
    """Records partials and answers from a fixed verdict (or raises)."""

    def __init__(self, complete: bool = True, *, raises: Exception | None = None) -> None:
        self.complete = complete
        self.raises = raises
        self.calls: list[str] = []

    def is_complete(self, partial_transcript: str) -> bool:
        self.calls.append(partial_transcript)
        if self.raises is not None:
            raise self.raises
        return self.complete


class BadVerdictClassifier:
    """Returns a non-bool, which must not be read as positive evidence."""

    def __init__(self, verdict) -> None:
        self.verdict = verdict

    def is_complete(self, partial_transcript: str):
        return self.verdict


class FakeAudioSource:
    """Injected chunk feed + the PCM blob the pipeline would transcribe."""

    def __init__(self, chunks, audio: bytes = b"pcm", *, audio_error=None) -> None:
        self._chunks = list(chunks)
        self._audio = audio
        self._audio_error = audio_error
        self.audio_calls = 0

    def chunks(self):
        yield from self._chunks

    def audio(self) -> bytes:
        self.audio_calls += 1
        if self._audio_error is not None:
            raise self._audio_error
        return self._audio


class ExplodingSource:
    """Fails after yielding whatever was given first."""

    def __init__(self, before: list[SpeechChunk], exc: Exception) -> None:
        self._before = before
        self._exc = exc

    def chunks(self):
        yield from self._before
        raise self._exc

    def audio(self) -> bytes:
        return b"pcm"


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def feed_silence(
    controller: EndpointingController, total_ms: float, *, step_ms: float = 50.0
) -> EndpointDecision:
    """Feed `total_ms` of silence in fixed chunks, stopping at the endpoint."""
    remaining = total_ms
    decision = EndpointDecision(fired=False)
    while remaining > 0:
        step = min(step_ms, remaining)
        decision = controller.feed_chunk(
            SpeechChunk(speech=False, duration_s=step / 1000.0)
        )
        remaining -= step
        if decision.fired:
            break
    return decision


def feed_silence_vad(vad: SilenceVad, total_ms: float, *, step_ms: float = 50.0) -> float:
    remaining = total_ms
    silence = 0.0
    while remaining > 0:
        step = min(step_ms, remaining)
        silence = vad.observe(SpeechChunk(speech=False, duration_s=step / 1000.0))
        remaining -= step
    return silence


# --------------------------------------------------------------------------
# Constants are design targets, not measurements
# --------------------------------------------------------------------------


def test_documented_target_constants() -> None:
    """The ~400ms / ~350ms numbers are design targets and stay ordered."""
    assert DEFAULT_VAD_FLOOR_S == pytest.approx(0.400)
    assert DEFAULT_ACCELERATOR_SILENCE_S == pytest.approx(0.350)
    assert DEFAULT_ACCELERATOR_SILENCE_S < DEFAULT_VAD_FLOOR_S


# --------------------------------------------------------------------------
# VAD floor: the hard endpoint
# --------------------------------------------------------------------------


def test_vad_floor_fires_after_400ms_of_silence() -> None:
    controller = EndpointingController()

    before_floor = feed_silence(controller, 350.0)
    assert before_floor.fired is False
    assert before_floor.silence_s == pytest.approx(0.350)

    at_floor = controller.feed_chunk(SpeechChunk(speech=False, duration_s=0.050))
    assert at_floor.fired is True
    assert at_floor.reason is EndpointReason.VAD_FLOOR
    assert at_floor.silence_s == pytest.approx(0.400)
    assert at_floor.classifier_evidence is None


def test_speech_resets_the_silence_accumulator() -> None:
    controller = EndpointingController()

    feed_silence(controller, 300.0)
    assert controller.silence_s == pytest.approx(0.300)

    reset = controller.feed_chunk(SpeechChunk(speech=True, duration_s=0.050))
    assert reset.fired is False
    assert controller.silence_s == 0.0

    after_reset = feed_silence(controller, 300.0)
    assert after_reset.fired is False
    assert after_reset.silence_s == pytest.approx(0.300)


def test_floor_and_accelerator_are_configurable() -> None:
    controller = EndpointingController(floor_s=0.200, accelerator_s=0.150)

    assert feed_silence(controller, 150.0).fired is False
    assert feed_silence(controller, 50.0).reason is EndpointReason.VAD_FLOOR


def test_unclear_chunk_is_no_evidence_and_does_not_advance_silence() -> None:
    """An unclear VAD frame claims nothing: it adds no silence."""
    controller = EndpointingController()
    feed_silence(controller, 350.0)

    unclear = controller.feed_chunk(SpeechChunk(speech=None, duration_s=0.050))

    assert unclear.fired is False
    assert unclear.silence_s == pytest.approx(0.350), "unclear data must not fabricate silence"
    assert controller.feed_chunk(
        SpeechChunk(speech=False, duration_s=0.050)
    ).reason is EndpointReason.VAD_FLOOR


def test_invalid_duration_is_no_evidence() -> None:
    controller = EndpointingController()
    feed_silence(controller, 300.0)

    for bad in (-0.050, float("nan"), float("inf")):
        decision = controller.feed_chunk(SpeechChunk(speech=False, duration_s=bad))
        assert decision.fired is False

    assert controller.silence_s == pytest.approx(0.300)


@pytest.mark.parametrize("garbage", [None, "x", {"speech": False}, 42])
def test_malformed_frame_mid_stream_is_no_evidence(garbage) -> None:
    """One garbage frame must not raise and must not stop the floor."""
    controller = EndpointingController()
    feed_silence(controller, 350.0)

    decision = controller.feed_chunk(garbage)

    assert decision.fired is False
    assert decision.silence_s == pytest.approx(0.350)
    assert feed_silence(controller, 50.0).reason is EndpointReason.VAD_FLOOR


def test_garbage_frames_mixed_with_silence_still_reach_the_floor() -> None:
    chunks: list[object] = []
    for _ in range(8):
        chunks.append(None)  # unrecognized frame: no evidence
        chunks.append(SpeechChunk(speech=False, duration_s=0.050))

    decision = EndpointingController().run(FakeAudioSource(chunks))

    assert decision.fired is True
    assert decision.reason is EndpointReason.VAD_FLOOR, "no SOURCE_FAILED for bad frames"


def test_all_garbage_source_never_raises_and_still_produces_a_hard_endpoint() -> None:
    """Garbage-only frames are no evidence; the stream's end still fires.

    They cannot advance the silence floor without fabricating silence, so a
    finite garbage-only stream ends as SOURCE_ENDED — never SOURCE_FAILED and
    never an exception. Garbage interleaved with real silence reaches the floor
    (see the test above).
    """
    source = FakeAudioSource([None, "x", {"speech": False}, 42])

    decision = EndpointingController().run(source)

    assert decision.fired is True
    assert decision.reason is EndpointReason.SOURCE_ENDED
    assert decision.detail is None


def test_clock_measures_chunk_gaps_when_duration_is_omitted() -> None:
    clock = FakeClock()
    controller = EndpointingController(clock=clock)

    controller.feed_chunk(SpeechChunk(speech=True))
    clock.advance_ms(50)
    assert controller.feed_chunk(SpeechChunk(speech=False)).silence_s == pytest.approx(0.050)
    clock.advance_ms(100)
    assert controller.feed_chunk(SpeechChunk(speech=False)).silence_s == pytest.approx(0.150)


def test_explicit_duration_wins_over_the_clock() -> None:
    clock = FakeClock()
    controller = EndpointingController(clock=clock)

    controller.feed_chunk(SpeechChunk(speech=True))
    clock.advance_ms(5_000)
    decision = controller.feed_chunk(SpeechChunk(speech=False, duration_s=0.050))

    assert decision.silence_s == pytest.approx(0.050)


def test_silence_vad_is_usable_on_its_own() -> None:
    vad = SilenceVad(floor_s=0.200)

    assert feed_silence_vad(vad, 150.0) == pytest.approx(0.150)
    assert vad.floor_reached is False
    assert feed_silence_vad(vad, 50.0) == pytest.approx(0.200)
    assert vad.floor_reached is True
    vad.reset()
    assert vad.silence_s == 0.0
    assert vad.floor_reached is False


# --------------------------------------------------------------------------
# Classifier accelerator: fires sooner only with VAD silence
# --------------------------------------------------------------------------


def test_complete_classifier_fires_at_accelerator_before_floor() -> None:
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)

    assert controller.observe_partial("open chrome") is True
    assert feed_silence(controller, 300.0).fired is False

    accelerated = feed_silence(controller, 50.0)
    assert accelerated.fired is True
    assert accelerated.reason is EndpointReason.CLASSIFIER
    assert accelerated.silence_s == pytest.approx(0.350)
    assert accelerated.classifier_evidence is True
    assert classifier.calls == ["open chrome"]


def test_incomplete_classifier_suppresses_early_fire_but_not_the_floor() -> None:
    classifier = StubClassifier(complete=False)
    controller = EndpointingController(classifier)
    controller.observe_partial("open chrome to")

    early_window = feed_silence(controller, 350.0)
    assert early_window.fired is False, "mid-thought must not be accelerated"
    assert early_window.classifier_evidence is False

    at_floor = feed_silence(controller, 50.0)
    assert at_floor.fired is True
    assert at_floor.reason is EndpointReason.VAD_FLOOR


def test_dead_classifier_falls_back_to_the_floor_without_raising() -> None:
    classifier = StubClassifier(raises=RuntimeError("classifier offline"))
    controller = EndpointingController(classifier)

    assert controller.observe_partial("open chrome") is None
    assert feed_silence(controller, 350.0).fired is False

    at_floor = feed_silence(controller, 50.0)
    assert at_floor.fired is True
    assert at_floor.reason is EndpointReason.VAD_FLOOR
    assert at_floor.classifier_evidence is None


def test_classifier_evidence_alone_never_fires_the_endpoint() -> None:
    """No VAD silence ⇒ no endpoint, however sure the classifier is."""
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)
    controller.observe_partial("open chrome")

    for _ in range(20):
        decision = controller.feed_chunk(SpeechChunk(speech=True, duration_s=0.050))
        assert decision.fired is False

    # Speech cleared the earlier evidence; a fresh partial re-arms it.
    controller.observe_partial("open chrome please")
    assert feed_silence(controller, 300.0).fired is False
    assert feed_silence(controller, 50.0).reason is EndpointReason.CLASSIFIER


def test_speech_clears_stale_classifier_evidence() -> None:
    """Evidence from a finished sentence must not accelerate the next one."""
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)
    controller.observe_partial("open chrome")

    feed_silence(controller, 200.0)
    controller.feed_chunk(SpeechChunk(speech=True, duration_s=0.050))

    stale_window = feed_silence(controller, 350.0)
    assert stale_window.fired is False
    assert stale_window.classifier_evidence is None

    assert feed_silence(controller, 50.0).reason is EndpointReason.VAD_FLOOR


def test_classifier_not_consulted_without_a_partial() -> None:
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)

    decision = feed_silence(controller, 400.0)

    assert decision.reason is EndpointReason.VAD_FLOOR
    assert classifier.calls == []


def test_empty_partial_is_no_evidence_and_not_sent_to_the_classifier() -> None:
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)

    assert controller.observe_partial("   ") is None
    assert classifier.calls == []
    assert feed_silence(controller, 350.0).fired is False
    assert feed_silence(controller, 50.0).reason is EndpointReason.VAD_FLOOR


def test_each_partial_is_offered_to_the_classifier() -> None:
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)

    controller.observe_partial("open")
    controller.observe_partial("open chrome")

    assert classifier.calls == ["open", "open chrome"]


def test_non_bool_classifier_answer_is_no_evidence() -> None:
    """Only an explicit True accelerates; truthy data is not a verdict."""
    controller = EndpointingController(BadVerdictClassifier("yes"))
    controller.observe_partial("open chrome")

    decision = feed_silence(controller, 350.0)
    assert decision.fired is False
    assert decision.classifier_evidence is None


def test_no_classifier_means_vad_floor_only() -> None:
    controller = EndpointingController(classifier=None)

    assert feed_silence(controller, 350.0).fired is False
    assert feed_silence(controller, 50.0).reason is EndpointReason.VAD_FLOOR


def test_feed_chunk_never_calls_the_classifier() -> None:
    """The hard endpoint path is structurally classifier-free."""
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)
    controller.observe_partial("open chrome")
    calls_after_partial = list(classifier.calls)

    feed_silence(controller, 400.0)

    assert classifier.calls == calls_after_partial


def test_endpoint_is_terminal_until_reset() -> None:
    classifier = StubClassifier(complete=True)
    controller = EndpointingController(classifier)
    fired = feed_silence(controller, 400.0)

    after = controller.feed_chunk(SpeechChunk(speech=True, duration_s=0.050))
    assert after == fired, "a committed endpoint must not be re-decided"

    controller.observe_partial("late partial")
    assert classifier.calls == [], "nothing is classified after the endpoint"

    controller.reset()
    assert controller.silence_s == 0.0
    controller.observe_partial("new thought")
    feed_silence(controller, 350.0)
    assert controller.feed_chunk(
        SpeechChunk(speech=False, duration_s=0.0)
    ).reason is EndpointReason.CLASSIFIER


# --------------------------------------------------------------------------
# Audio source seam: an ended/failed source still produces a hard endpoint
# --------------------------------------------------------------------------


def test_run_consumes_the_source_until_the_endpoint() -> None:
    consumed: list[SpeechChunk] = []

    class CountingSource:
        def chunks(self):
            yield SpeechChunk(speech=True, duration_s=0.050)
            for _ in range(20):
                chunk = SpeechChunk(speech=False, duration_s=0.050)
                consumed.append(chunk)
                yield chunk

        def audio(self) -> bytes:
            return b"pcm"

    decision = EndpointingController().run(CountingSource())

    assert decision.fired is True
    assert decision.reason is EndpointReason.VAD_FLOOR
    assert len(consumed) == 8, "must stop consuming at the floor, not drain the stream"


def test_source_exhaustion_still_fires_a_hard_endpoint() -> None:
    # Empty stream: no silence, no classifier, no hang.
    source = FakeAudioSource([])

    decision = EndpointingController().run(source)

    assert decision.fired is True
    assert decision.reason is EndpointReason.SOURCE_ENDED


def test_source_failure_still_fires_a_hard_endpoint() -> None:
    source = ExplodingSource(
        [SpeechChunk(speech=True, duration_s=0.050)], OSError("microphone unplugged")
    )

    decision = EndpointingController().run(source)

    assert decision.fired is True
    assert decision.reason is EndpointReason.SOURCE_FAILED
    assert "microphone unplugged" in (decision.detail or "")


def test_source_failure_fires_without_consulting_the_classifier() -> None:
    """The failure path is structurally classifier-free, not just dead-safe."""
    classifier = StubClassifier(raises=RuntimeError("classifier offline"))
    controller = EndpointingController(classifier)

    decision = controller.run(
        ExplodingSource([SpeechChunk(speech=True)], OSError("capture died"))
    )

    assert decision.fired is True
    assert decision.reason is EndpointReason.SOURCE_FAILED
    assert classifier.calls == [], "the failure path must never consult the classifier"


def test_run_resets_state_between_turns() -> None:
    controller = EndpointingController()
    first = controller.run(FakeAudioSource([SpeechChunk(False, 0.500)]))
    assert first.fired is True

    second = controller.run(FakeAudioSource([SpeechChunk(False, 0.050)]))

    # Reset happened: the new turn is not immediately terminal and its silence
    # is measured from zero (otherwise the old fired decision would return).
    assert second.reason is EndpointReason.SOURCE_ENDED
    assert second.silence_s == pytest.approx(0.050)


# --------------------------------------------------------------------------
# Constructor misuse: the only fail-loud path
# --------------------------------------------------------------------------


@pytest.mark.parametrize("floor", [0, -0.1, float("nan"), float("inf")])
def test_invalid_floor_raises(floor) -> None:
    with pytest.raises(ValueError):
        EndpointingController(floor_s=floor)


@pytest.mark.parametrize("accelerator", [-0.1, 0.400, 0.500, float("nan")])
def test_invalid_accelerator_raises(accelerator) -> None:
    with pytest.raises(ValueError):
        EndpointingController(accelerator_s=accelerator)


def test_classifier_without_is_complete_raises() -> None:
    with pytest.raises(ValueError):
        EndpointingController(object())  # type: ignore[arg-type]


def test_non_callable_clock_raises() -> None:
    with pytest.raises(ValueError):
        EndpointingController(clock=42)  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Integration with the pipeline's trigger seam
# --------------------------------------------------------------------------


def test_pipeline_audio_source_is_the_endpointing_trigger() -> None:
    from thera.contracts import ActionSequence, Step
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class SourceSTT:
        def transcribe(self, audio: bytes) -> str:
            assert audio == b"endpointed-pcm"
            return "open chrome"

    class Recorder:
        def __init__(self) -> None:
            self.seen: list[Step] = []

        def execute(self, step):
            from thera.contracts import StepResult

            self.seen.append(step)
            return StepResult(step=step, exit_code=0)

    class Planner:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def plan(self, transcript, pc_profile=None):
            self.calls.append(transcript)
            return ActionSequence(steps=[Step("xdg-open", {"target": "chrome"})])

    planner = Planner()
    controller = Recorder()
    source = FakeAudioSource(
        [SpeechChunk(True, 0.050)] + [SpeechChunk(False, 0.050)] * 8,
        audio=b"endpointed-pcm",
    )
    pipeline = Pipeline(
        stt=SourceSTT(),
        planner=planner,
        executor=Executor(controller),
        endpointing=EndpointingController(clock=FakeClock()),
    )

    result = pipeline.handle_audio_source(source)

    assert result.succeeded is True
    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.VAD_FLOOR
    assert planner.calls == ["open chrome"]
    assert source.audio_calls == 1
    assert len(controller.seen) == 1


def test_pipeline_garbage_frames_do_not_escape_as_exceptions() -> None:
    from thera.contracts import ActionSequence, Step
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class SourceSTT:
        def transcribe(self, audio: bytes) -> str:
            return "open chrome"

    class Planner:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def plan(self, transcript, pc_profile=None):
            self.calls.append(transcript)
            return ActionSequence(steps=[Step("xdg-open", {"target": "chrome"})])

    class Recorder:
        def execute(self, step):
            from thera.contracts import StepResult

            return StepResult(step=step, exit_code=0)

    planner = Planner()
    chunks: list[object] = [None, "x", {"speech": False}, 42]
    chunks += [SpeechChunk(False, 0.050)] * 8
    source = FakeAudioSource(chunks, audio=b"endpointed-pcm")
    pipeline = Pipeline(
        stt=SourceSTT(),
        planner=planner,
        executor=Executor(Recorder()),
        endpointing=EndpointingController(clock=FakeClock()),
    )

    result = pipeline.handle_audio_source(source)

    assert result.succeeded is True
    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.VAD_FLOOR
    assert planner.calls == ["open chrome"]


def test_pipeline_source_failure_stops_without_acting_on_truncated_audio() -> None:
    """The endpoint still fires, but a dead capture is not a transcript."""
    from thera.contracts import ActionSequence
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class SourceSTT:
        def transcribe(self, audio: bytes) -> str:  # pragma: no cover - must not run
            raise AssertionError("truncated audio must not reach STT")

    class Planner:
        def plan(self, transcript, pc_profile=None):  # pragma: no cover
            raise AssertionError("truncated audio must not reach the planner")

    class Recorder:
        def execute(self, step):  # pragma: no cover
            raise AssertionError("truncated audio must not reach the OS")

    events: list = []  # HudEvents, appended by the emit seam
    source = ExplodingSource([SpeechChunk(True, 0.050)], OSError("capture died"))
    pipeline = Pipeline(
        stt=SourceSTT(),
        planner=Planner(),
        executor=Executor(Recorder()),
        emit=events.append,
        endpointing=EndpointingController(clock=FakeClock()),
    )

    result = pipeline.handle_audio_source(source)

    assert result.succeeded is False
    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.SOURCE_FAILED
    assert "capture died" in (result.error or "")
    assert result.sequence == ActionSequence(steps=[])
    assert events[-1].state.value == "stopped"


def test_pipeline_reports_an_audio_retrieval_failure_without_raising() -> None:
    from thera.contracts import ActionSequence
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class SourceSTT:
        def transcribe(self, audio: bytes) -> str:  # pragma: no cover - must not run
            raise AssertionError("STT must not run without audio")

    class Planner:
        def plan(self, transcript, pc_profile=None):  # pragma: no cover
            raise AssertionError("planner must not run without audio")

    class Recorder:
        def execute(self, step):  # pragma: no cover
            raise AssertionError("executor must not run without audio")

    events: list = []  # HudEvents, appended by the emit seam
    source = FakeAudioSource(
        [SpeechChunk(True, 0.050)] + [SpeechChunk(False, 0.050)] * 8,
        audio_error=OSError("audio buffer unavailable"),
    )
    pipeline = Pipeline(
        stt=SourceSTT(),
        planner=Planner(),
        executor=Executor(Recorder()),
        emit=events.append,
        endpointing=EndpointingController(clock=FakeClock()),
    )

    result = pipeline.handle_audio_source(source)

    assert result.succeeded is False
    assert "audio buffer unavailable" in (result.error or "")
    assert result.sequence == ActionSequence(steps=[])
    assert result.endpoint is not None
    assert result.endpoint.fired is True
    assert events[-1].state.value == "stopped"


def test_manual_utterance_has_no_endpoint_decision() -> None:
    from thera.contracts import ActionSequence
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class FakeSTT:
        def transcribe(self, audio: bytes) -> str:
            return "open chrome"

    class Planner:
        def plan(self, transcript, pc_profile=None):
            return ActionSequence(steps=[])

    class Recorder:
        def execute(self, step):  # pragma: no cover
            raise AssertionError("empty sequence")

    pipeline = Pipeline(
        stt=FakeSTT(), planner=Planner(), executor=Executor(Recorder())
    )

    result = pipeline.handle_utterance(b"push-to-talk-blob")

    assert result.endpoint is None


def test_pipeline_rejects_a_malformed_endpointing_controller() -> None:
    from thera.contracts import ActionSequence
    from thera.execution.executor import Executor
    from thera.execution.pipeline import Pipeline

    class FakeSTT:
        def transcribe(self, audio: bytes) -> str:
            return ""

    class Planner:
        def plan(self, transcript, pc_profile=None):
            return ActionSequence(steps=[])

    class Recorder:
        def execute(self, step):  # pragma: no cover
            raise AssertionError

    with pytest.raises(ValueError):
        Pipeline(
            stt=FakeSTT(),
            planner=Planner(),
            executor=Executor(Recorder()),
            endpointing=object(),  # type: ignore[arg-type]
        )


# --------------------------------------------------------------------------
# Ticket 27: reconfigure — swap the accelerator for the NEXT partial
# --------------------------------------------------------------------------


def test_reconfigure_swaps_the_accelerator_for_the_next_partial() -> None:
    """The swapped-in classifier answers the next partial; the swapped-out one
    sees nothing. Silence and terminal state are untouched."""
    old = StubClassifier(False)
    controller = EndpointingController(old)
    replacement = StubClassifier(True)

    controller.reconfigure(replacement)

    assert controller.observe_partial("open the browser") is True
    assert old.calls == [], "the swapped-out classifier must see nothing"
    assert replacement.calls == ["open the browser"]


def test_reconfigure_never_re_decides_a_committed_turn() -> None:
    """A key change between turns must not reopen an endpoint that fired: the
    committed decision stands and no further partial is offered."""
    clock = FakeClock()
    controller = EndpointingController(StubClassifier(True), clock=clock)
    controller.reset()
    controller.observe_partial("done")
    # Reach the hard floor with silence frames.
    decision = controller.feed_chunk(SpeechChunk(speech=False, duration_s=DEFAULT_VAD_FLOOR_S))
    assert decision.fired is True
    assert controller.fired == decision

    replacement = StubClassifier(True)
    controller.reconfigure(replacement)

    assert controller.fired == decision
    assert controller.observe_partial("late partial") is None
    assert replacement.calls == []


def test_reconfigure_validates_the_classifier_shape_like_the_constructor() -> None:
    from typing import cast

    from thera.audio.endpointing import CompletenessClassifier

    old = StubClassifier(False)
    controller = EndpointingController(old)

    with pytest.raises(ValueError):
        controller.reconfigure(cast(CompletenessClassifier, object()))

    # A wrong shape swapped nothing: the original classifier still answers.
    assert controller.observe_partial("still here") is False
    assert old.calls == ["still here"]
