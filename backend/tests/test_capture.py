"""Voice capture front-end (ticket 19): fake PCM frames → real endpointing →
the real pipeline voice path, plus the runtime typed-goal entry surfaces.

No real audio device is ever touched (A2): the ``FrameReader`` / ``SpeechFlags``
seams are injected with fakes that drive synthetic silence/speech frames
through the REAL ``EndpointingController`` and the REAL composition (real
``Pipeline``, ``Executor``, ``BargeInController``, ``ChatLog``,
``DeferredQueue`` — only machine-external seams faked, the same style as
``tests.test_composition``). The one test exercising the production
``sounddevice`` reader runs only where PortAudio is absent (there its
import/open-failure path is real); where PortAudio exists, opening a device is
not hermetic and the test skips — stated, never faked.
"""

from __future__ import annotations

import json
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, cast

import pytest

from thera.audio.capture import (
    CaptureCause,
    CaptureEnded,
    FrameReader,
    MicAudioSource,
    MicCaptureDegraded,
    MicCaptureService,
    MicCaptureStarted,
    SilenceTurn,
    SoundDeviceFrameReader,
    SpeechFlags,
    SpeechTurnDispatched,
    WebRtcVadFlags,
    classify_capture_failure,
    start_mic_capture,
)
from thera.audio.endpointing import EndpointReason, EndpointingController
from thera.composition import (
    Composition,
    InterruptRequested,
    TypedGoalDropped,
    TypedGoalQueued,
    TypedGoalStarted,
    ProviderSeams,
    boot,
)
from thera.interrupts.barge_in import Abort, Ignore
from thera.queue.deferred import InvalidSidecarCommand
from tests.composition_fakes import (
    FakeHttpClient,
    GatedRunner,
    canned_profile_factory,
    classifier_label_reply,
    tier1_plan_reply,
)


# ---------------------------------------------------------------------------
# Fakes: synthetic PCM frames and a speech-flag mapping
# ---------------------------------------------------------------------------

#: One 30 ms frame of 16 kHz mono 16-bit PCM = 960 bytes (the capture cadence;
#: two bytes per sample).
FRAME_BYTES = 960

SILENCE_FRAME = b"\x00\x00" * 480
LOUD_FRAME = b"\x11\x22" * 480

#: Silence frames that reach the 400 ms VAD floor (14 × 30 ms = 420 ms ≥ 0.4 s;
#: the floor is the settled ticket-09 design target).
FLOOR_FRAMES = 14


class FakeReader:
    """``FrameReader`` fake: scripted frames; exhausted → the device died."""

    def __init__(self, *frames: bytes) -> None:
        self._frames = list(frames)
        self.reads = 0

    def read_frame(self) -> bytes:
        self.reads += 1
        if not self._frames:
            raise OSError("input stream ended (device vanished)")
        return self._frames.pop(0)


class LoudFlags:
    """``SpeechFlags`` fake, independently derived: digital zero amplitude is
    silence, anything non-zero is speech (three-valued contract kept)."""

    def __init__(self) -> None:
        self.calls = 0

    def classify(self, frame: bytes) -> bool | None:
        self.calls += 1
        assert isinstance(frame, bytes)
        return frame != SILENCE_FRAME


class SizeFlags:
    """The three-valued mapping the real front-end owns, derived from frame
    shape: a wrong-size frame is unclear (no evidence), a right-size frame is
    speech iff it is not digital silence."""

    def classify(self, frame: bytes) -> bool | None:
        if len(frame) != FRAME_BYTES:
            return None
        return frame != SILENCE_FRAME


class FakeTranscriber:
    """The pipeline STT seam: one canned committed transcript, no network."""

    def __init__(self, transcript: str = "open the browser") -> None:
        self.transcript = transcript
        self.calls = 0

    def transcribe(self, audio: bytes) -> str:
        self.calls += 1
        assert isinstance(audio, bytes) and audio
        return self.transcript


# ---------------------------------------------------------------------------
# Composition harness (test_composition._compose style + ticket-19 seams)
# ---------------------------------------------------------------------------


@dataclass
class Booted:
    """The composed app plus every fake a ticket-19 test observes."""

    composition: Composition
    lines: list[str] = field(default_factory=list)
    spawn_record: list[Callable[[], None]] = field(default_factory=list)
    runner: GatedRunner | None = None
    transcriber: FakeTranscriber | None = None
    tier1: FakeHttpClient | None = None


def _voice_boot(
    tmp_path: Path,
    *,
    frames: FrameReader | None = None,
    flags: SpeechFlags | None = None,
    voice_capture: bool = False,
    tier1_replies: list | None = None,
    classifier_replies: list | None = None,
    runner: GatedRunner | None = None,
    transcriber: FakeTranscriber | None = None,
    spawn: Callable[[Callable[[], None]], None] | None = None,
) -> Booted:
    settings_path = tmp_path / "settings.json"
    if voice_capture:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        settings_path.write_text(
            json.dumps({"voice_capture": True}), encoding="utf-8"
        )

    lines: list[str] = []
    spawn_record: list[Callable[[], None]] = []

    def spawn_recorder(target: Callable[[], None]) -> None:
        spawn_record.append(target)

    runner = runner if runner is not None else GatedRunner()
    transcriber = transcriber if transcriber is not None else FakeTranscriber()
    tier1 = FakeHttpClient(*(tier1_replies or []))
    interrupt_classifier = FakeHttpClient(*(classifier_replies or []))
    composed = boot(
        settings_path,
        episodes_path=tmp_path / "memory" / "episodes.db",
        profile_path=tmp_path / "pc_profile.json",
        keys_path=tmp_path / "keys.json",
        classifier_api_key="test-classifier-key",
        tier1_api_key="test-tier1-key",
        seams=ProviderSeams(
            tier1_http=tier1,
            classifier_http=interrupt_classifier,
            controller_runner=runner,
            profile_builder=canned_profile_factory(),
            memory_snapshot=lambda: None,
            frame_write=lines.append,
            stt=transcriber,
            frame_reader=frames,
            speech_flags=flags,
            spawn_thread=spawn if spawn is not None else spawn_recorder,
        ),
    )
    return Booted(
        composition=composed,
        lines=lines,
        spawn_record=spawn_record,
        runner=runner,
        transcriber=transcriber,
        tier1=tier1,
    )


def _chat_kinds(booted: Booted) -> list[str]:
    return [
        frame["chat"]["kind"]
        for frame in map(json.loads, booted.lines)
        if "chat" in frame
    ]


def _do_nothing_turn(source: "MicAudioSource") -> object:
    """A voice-entry stand-in for seam-level service tests."""
    return cast("object", None)


# ---------------------------------------------------------------------------
# MicAudioSource: the capture → SpeechChunk evidence boundary (unit level)
# ---------------------------------------------------------------------------


def test_prime_finds_the_speech_onset_and_keeps_the_captured_pcm():
    flags = LoudFlags()
    source = MicAudioSource(
        FakeReader(SILENCE_FRAME, SILENCE_FRAME, LOUD_FRAME), flags
    )

    assert source.prime() is True
    assert source.has_speech is True
    assert flags.calls == 3
    # The captured blob is the genuinely recorded PCM, never a fabrication:
    assert source.audio() == SILENCE_FRAME + SILENCE_FRAME + LOUD_FRAME


def test_a_quiet_window_capped_without_speech_dispatches_nothing():
    source = MicAudioSource(
        FakeReader(*[SILENCE_FRAME] * 10), LoudFlags(), max_utterance_s=6 * 0.030
    )

    assert source.prime() is False
    assert source.has_speech is False
    assert source.failure is None


def test_a_reader_failure_during_priming_is_external_trouble_not_silence():
    source = MicAudioSource(FakeReader(SILENCE_FRAME, SILENCE_FRAME), LoudFlags())

    assert source.prime() is False
    assert source.has_speech is False
    assert isinstance(source.failure, OSError)


def test_prime_after_a_stop_request_never_reads_a_frame():
    stop = threading.Event()
    reader = FakeReader(SILENCE_FRAME, SILENCE_FRAME)
    source = MicAudioSource(reader, LoudFlags(), stop=stop)
    stop.set()

    assert source.prime() is False
    assert reader.reads == 0


def test_chunks_feed_the_real_endpointing_controller_until_the_vad_floor():
    """The real ticket-09 endpointing on injected flags: speech onset first,
    then enough 30 ms silence frames to reach the VAD floor endpoint — the
    settled design, unmoved (the capture loop owns no endpoint policy)."""
    source = MicAudioSource(
        FakeReader(LOUD_FRAME, *[SILENCE_FRAME] * FLOOR_FRAMES), LoudFlags()
    )
    assert source.prime() is True
    controller = EndpointingController()  # VAD-floor-only: classifier-free

    decision = controller.run(source)

    assert decision.fired is True
    assert decision.reason is EndpointReason.VAD_FLOOR
    assert len(source.audio()) // FRAME_BYTES == 1 + FLOOR_FRAMES


def test_a_misshapen_frame_is_unclear_evidence_and_speech_still_endspoints():
    garbage = b"\x01\x02" * 100  # wrong size for the 30 ms frame shape
    source = MicAudioSource(
        FakeReader(garbage, LOUD_FRAME, *[SILENCE_FRAME] * FLOOR_FRAMES),
        SizeFlags(),
    )

    assert source.prime() is True  # the garbage frame claimed nothing
    decision = EndpointingController().run(source)

    assert decision.fired is True
    assert decision.reason is EndpointReason.VAD_FLOOR
    assert source.audio().startswith(garbage)


def test_an_endless_speech_flagged_stream_is_capped_at_the_window_target():
    """A noisy device / stuck VAD cannot hold the endpoint hostage: the
    captured window is capped (a labelled design target, A5) and the turn
    ends with the window captured so far."""
    source = MicAudioSource(
        FakeReader(*[LOUD_FRAME] * 10), LoudFlags(), max_utterance_s=3 * 0.030
    )
    assert source.prime() is True

    chunks = list(source.chunks())

    assert len(chunks) == 2  # 30 ms primed + 2 × 30 ms = the 90 ms window
    assert source.audio() == LOUD_FRAME * 3


# ---------------------------------------------------------------------------
# classify_capture_failure: parse-time policy over synthetic messages (A4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (ImportError("No module named 'sounddevice'"), CaptureCause.AUDIO_EXTRA_MISSING),
        (OSError("Device or resource busy [PaErrorCode -9985]"), CaptureCause.DEVICE_BUSY),
        (OSError("Permission denied"), CaptureCause.PERMISSION_DENIED),
        (RuntimeError("No default input device available"), CaptureCause.NO_DEVICE),
        (OSError("PortAudio library not found"), CaptureCause.NO_DEVICE),
        (ValueError("Invalid sample rate"), CaptureCause.OPEN_FAILED),
    ],
)
def test_capture_failures_classify_by_their_own_message(exc, expected):
    assert classify_capture_failure(exc) is expected


# ---------------------------------------------------------------------------
# The production front-ends behind the seams (import-gated, honestly)
# ---------------------------------------------------------------------------


def test_start_mic_capture_degrades_labelled_when_the_audio_extra_is_missing(
    monkeypatch,
):
    """No ``sounddevice``/``webrtcvad`` → one labelled ``MicCaptureDegraded``;
    nothing is started and nothing raises out of the boot seam (A3)."""
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    monkeypatch.setitem(sys.modules, "webrtcvad", None)
    lines: list[str] = []

    start = start_mic_capture(on_turn=_do_nothing_turn, log=lines.append)

    assert isinstance(start, MicCaptureDegraded)
    assert start.cause is CaptureCause.AUDIO_EXTRA_MISSING
    assert "sounddevice" in start.reason
    assert lines == [], "the composition owns the one honest boot line"


def test_web_rtc_flags_classify_real_frames_when_the_extra_is_installed():
    """The REAL webrtcvad path (runs only where ``[audio]`` is installed): a
    flat line is not speech, a broadband tone is, and a misshapen frame is
    pinned as the degraded no-evidence value."""
    pytest.importorskip("webrtcvad")
    flags = WebRtcVadFlags()

    assert flags.classify(SILENCE_FRAME) is not True
    assert flags.classify(LOUD_FRAME) is True
    assert flags.classify(b"\x00") is None  # wrong size: unclear, pinned


def test_a_real_flagged_stream_endspoints_through_the_real_controller():
    """Real VAD flags (extra installed) fed through the real controller: a
    loud onset then a generous silence window carries the VAD floor to a
    fired endpoint (WebRTC VAD has a short hangover after speech, so the
    window is sized for the floor without pinning its duration)."""
    if webrtcvad_missing():
        pytest.skip("the [audio] extra (webrtcvad) is not installed here")
    flags = WebRtcVadFlags()
    source = MicAudioSource(
        FakeReader(LOUD_FRAME, *[SILENCE_FRAME] * (FLOOR_FRAMES + 6)), flags
    )
    assert source.prime() is True

    decision = EndpointingController().run(source)

    assert decision.fired is True


def webrtcvad_missing() -> bool:
    try:
        import webrtcvad  # noqa: F401
    except ImportError:
        return True
    return False


def test_the_sounddevice_reader_degrades_labelled_where_portaudio_is_absent():
    """Where the extra is installed but PortAudio's native library is not,
    constructing the real reader is precisely the labelled no-device
    degradation; where PortAudio exists, opening a device is not hermetic."""
    try:
        import sounddevice  # noqa: F401
    except ImportError:
        pytest.skip("the [audio] extra (sounddevice) is not installed here")
    except OSError as exc:
        lines: list[str] = []
        start = start_mic_capture(on_turn=_do_nothing_turn, log=lines.append)
        assert isinstance(start, MicCaptureDegraded)
        assert start.cause is CaptureCause.NO_DEVICE
        assert "PortAudio" in start.reason
        del exc
    else:
        pytest.skip("PortAudio imports here; a device open is not hermetic")


# ---------------------------------------------------------------------------
# The composition's voice path: fake device frames → real pipeline turn
# ---------------------------------------------------------------------------


def test_fake_device_frames_run_the_whole_real_voice_turn(tmp_path):
    """The hermetic E2E: synthetic PCM frames → real composition
    (real endpointing + STT seam + Tier-1 + Executor + chat records)."""
    frames = FakeReader(
        SILENCE_FRAME, SILENCE_FRAME, LOUD_FRAME, *[SILENCE_FRAME] * FLOOR_FRAMES
    )
    booted = _voice_boot(
        tmp_path,
        voice_capture=True,
        frames=frames,
        flags=LoudFlags(),
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo spoken"}}])
        ],
    )
    composed = booted.composition
    voice = composed.voice
    assert isinstance(voice, MicCaptureStarted)
    service = voice.service
    assert booted.spawn_record == [service.run_forever]
    assert service.turns == 0

    turn = service.run_turn()

    assert isinstance(turn, SpeechTurnDispatched)
    result = turn.result
    assert result.succeeded is True
    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.VAD_FLOOR
    assert service.turns == 1
    assert booted.transcriber is not None and booted.transcriber.calls == 1
    assert ["bash", "-c", "echo spoken"] in booted.runner.calls
    kinds = _chat_kinds(booted)
    for expected in ("transcript", "plan", "action", "verdict"):
        assert expected in kinds, kinds


def test_a_mid_turn_device_death_is_a_hard_stop_never_a_transcript(tmp_path):
    """The settled ticket-09 termination: a source failure endpoints the turn
    as SOURCE_FAILED and the truncated capture never reaches STT/planning
    (pinning the degraded outcome, A7)."""
    transcriber = FakeTranscriber()
    frames = FakeReader(LOUD_FRAME, LOUD_FRAME)  # dies before any silence floor
    booted = _voice_boot(
        tmp_path,
        voice_capture=True,
        frames=frames,
        flags=LoudFlags(),
        transcriber=transcriber,
    )
    service = booted.composition.voice.service
    assert isinstance(booted.composition.voice, MicCaptureStarted)

    turn = service.run_turn()

    assert isinstance(turn, SpeechTurnDispatched)
    result = turn.result
    assert result.succeeded is False
    assert result.endpoint is not None
    assert result.endpoint.reason is EndpointReason.SOURCE_FAILED
    assert "input stream ended" in result.error
    assert transcriber.calls == 0
    assert booted.runner.calls == []


def test_the_voice_loop_spawns_off_the_protocol_thread_and_retires_honestly(
    tmp_path, capsys
):
    frames = FakeReader(SILENCE_FRAME, SILENCE_FRAME)
    booted = _voice_boot(
        tmp_path, voice_capture=True, frames=frames, flags=LoudFlags()
    )
    service = booted.composition.voice.service

    service.run_forever()

    # The turn never ran; the loop retired with exactly one honest line.
    assert service.turns == 0
    assert booted.tier1.calls == []
    err = capsys.readouterr().err
    assert err.count("voice capture: audio stream failed") == 1
    assert "typed path is fully functional" in err


def test_voice_capture_off_by_default_never_touches_the_seams(tmp_path, capsys):
    frames = FakeReader(SILENCE_FRAME)
    booted = _voice_boot(
        tmp_path,
        frames=frames,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo typed"}}])
        ],
    )

    assert booted.composition.voice is None
    assert booted.spawn_record == []
    assert frames.reads == 0
    err = capsys.readouterr().err
    assert "voice capture" not in err

    # And the typed path is the goal entry, fully functional:
    result = booted.composition.app.invoke("open the browser")
    assert result.succeeded is True
    assert ["bash", "-c", "echo typed"] in booted.runner.calls


# ---------------------------------------------------------------------------
# The service loop: silence dispatches nothing; the loop is deterministic
# ---------------------------------------------------------------------------


def test_the_service_never_dispatches_a_quiet_window():
    on_turn: list[object] = []
    service = MicCaptureService(
        on_turn=lambda source: on_turn.append(source) or cast("object", None),
        frames=FakeReader(*[SILENCE_FRAME] * 10),
        flags=LoudFlags(),
        log=lambda _line: None,
        max_utterance_s=6 * 0.030,
    )

    turn = service.run_turn()

    assert isinstance(turn, SilenceTurn)
    assert on_turn == []
    assert service.turns == 0


def test_the_service_loop_is_the_speech_onset_and_turn_sequence(tmp_path):
    frames = FakeReader(
        SILENCE_FRAME, LOUD_FRAME, *[SILENCE_FRAME] * FLOOR_FRAMES, SILENCE_FRAME
    )
    booted = _voice_boot(
        tmp_path,
        voice_capture=True,
        frames=frames,
        flags=LoudFlags(),
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo once"}}])
        ],
    )
    service = booted.composition.voice.service

    first = service.run_turn()
    assert isinstance(first, SpeechTurnDispatched)
    second = service.run_turn()  # the reader died after the first turn
    assert isinstance(second, CaptureEnded)


# ---------------------------------------------------------------------------
# The composition's runtime typed-goal entry (stdin ``invoke``)
# ---------------------------------------------------------------------------


def test_an_idle_window_stdout_invoke_runs_now_but_never_on_the_protocol_thread(
    tmp_path,
):
    booted = _voice_boot(
        tmp_path,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo typed"}}])
        ],
    )
    app = booted.composition.app

    outcome = app.stdin_command('{"type":"invoke","goal":"open the browser"}')

    assert isinstance(outcome, TypedGoalStarted)
    assert outcome.goal == "open the browser"
    # The turn did NOT run inline: the protocol loop stays free,
    # the goal sits on the spawn (worker) seam.
    assert booted.tier1.calls == []
    assert len(booted.spawn_record) == 1

    booted.spawn_record[0]()  # the worker thread's body

    assert len(booted.tier1.calls) == 1
    assert ["bash", "-c", "echo typed"] in booted.runner.calls
    for expected in ("transcript", "plan", "verdict"):
        assert expected in _chat_kinds(booted)


def test_a_stdout_invoked_goal_mid_flight_joins_the_fifo_and_drains(tmp_path):
    runner = GatedRunner(block_on_call=1)
    booted = _voice_boot(
        tmp_path,
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo two"}}]),
        ],
    )
    app = booted.composition.app
    first = app.stdin_command('{"type":"invoke","goal":"run one"}')
    assert isinstance(first, TypedGoalStarted)

    worker = threading.Thread(target=booted.spawn_record[0], name="typed-goal")
    worker.start()
    runner.arrived(1).wait()

    second = app.stdin_command('{"type":"invoke","goal":"run two"}')
    assert isinstance(second, TypedGoalQueued)
    assert "FIFO" in second.reason

    runner.proceed.set()
    worker.join()

    assert ["bash", "-c", "echo one"] in runner.calls
    assert ["bash", "-c", "echo two"] in runner.calls
    assert app.queue_length() == 0
    kinds = _chat_kinds(booted)
    assert kinds.count("transcript") == 2


def test_many_idle_window_stdout_invokes_serialize_never_race(tmp_path):
    runner = GatedRunner()
    booted = _voice_boot(
        tmp_path,
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": f"echo {n}"}}])
            for n in range(3)
        ],
    )
    app = booted.composition.app

    for n in range(3):
        outcome = app.stdin_command(f'{{"type":"invoke","goal":"goal {n}"}}')
        assert isinstance(outcome, TypedGoalStarted)
    assert len(booted.spawn_record) == 3

    for worker in booted.spawn_record:
        worker()

    assert app.queue_length() == 0
    assert _chat_kinds(booted).count("transcript") == 3


def test_a_blank_stdout_goal_degrades_without_spawning(tmp_path):
    booted = _voice_boot(tmp_path)

    outcome = booted.composition.app.stdin_command('{"type":"invoke","goal":"  "}')

    assert isinstance(outcome, InvalidSidecarCommand)
    assert outcome.reason
    assert booted.spawn_record == []
    assert booted.tier1.calls == []


def test_a_stdout_utterance_line_barges_in_the_in_flight_turn(tmp_path):
    """The transcript-level barge-in as ticket 10 shipped it, driven by the
    stdin protocol: abort kills the runner step mid-flight."""
    runner = GatedRunner(block_on_call=1)
    booted = _voice_boot(
        tmp_path,
        runner=runner,
        classifier_replies=[classifier_label_reply("abort")],
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo two"}}]),
        ],
    )
    app = booted.composition.app

    started = app.stdin_command('{"type":"invoke","goal":"do the thing"}')
    assert isinstance(started, TypedGoalStarted)
    worker = threading.Thread(target=booted.spawn_record[0], name="typed-goal")
    worker.start()
    runner.arrived(1).wait()

    outcome = app.stdin_command('{"type":"utterance","transcript":"stop"}')

    assert isinstance(outcome.decision, Abort)
    worker.join()

    assert runner.kill_calls == 1


def test_an_utterance_while_idle_is_deterministic_and_non_interrupting(tmp_path):
    """No execution is armed, so the barge-in seam has nothing to interrupt:
    the shipped idle semantics (an Ignore-labelled verdict), never a crash."""
    booted = _voice_boot(tmp_path)

    outcome = booted.composition.app.stdin_command(
        '{"type":"utterance","transcript":"open the browser"}'
    )

    assert isinstance(outcome.decision, Ignore)
    assert booted.tier1.calls == []


def test_an_explicit_interrupt_line_kills_the_running_step(tmp_path):
    """Ticket 24: the console's Stop / Alt+M line goes straight to the shared
    AbortToken (no classifier), kills the live step, and the turn ends
    ``stopped`` — never a fabricated success."""
    runner = GatedRunner(block_on_call=1)
    booted = _voice_boot(
        tmp_path,
        runner=runner,
        tier1_replies=[
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
        ],
    )
    app = booted.composition.app

    started = app.stdin_command('{"type":"invoke","goal":"do the thing"}')
    assert isinstance(started, TypedGoalStarted)
    worker = threading.Thread(target=booted.spawn_record[0], name="typed-goal")
    worker.start()
    runner.arrived(1).wait()

    outcome = app.stdin_command('{"type":"interrupt"}')

    assert isinstance(outcome, InterruptRequested)
    assert outcome.killed_step is True
    worker.join()

    assert runner.kill_calls == 1
    assert any('"state": "stopped"' in line for line in booted.lines)


    def test_a_failed_lazy_open_logs_its_one_line_never_a_duplicate_read_line(
        self, monkeypatch,
    ):
        """Open fault (e.g. device-busy) inside the same read: exactly ONE
        labelled stderr line — the open-failure note — not a second 'device
        read failed' line for the same fault (runbook: one line per attempt)."""
        import sys as _sys
        import types as _types

        class _BusyInput:
            def __init__(self, *args, **kwargs):
                raise OSError("device or resource busy")

        fake = _types.ModuleType("sounddevice")
        fake.RawInputStream = _BusyInput
        monkeypatch.setitem(_sys.modules, "sounddevice", fake)

        lines: list[str] = []
        reader = SoundDeviceFrameReader(log=lines.append)
        with pytest.raises(OSError):
            reader.read_frame()

        assert len(lines) == 1, lines
        assert "could not open audio input" in lines[0]
        assert "device read failed" not in lines[0]
        # Retired: the next read fails fast with no further logging.
        with pytest.raises(OSError):
            reader.read_frame()
        assert len(lines) == 1
