"""Voice capture front-end (ticket 19): mic PCM → SpeechChunk flags → the
real ticket-09 endpointing → the untouched pipeline voice path.

The settled division of labor is kept exactly, unmoved:

* The :class:`~thera.audio.capture.FrameReader` seam feeds PCM frames
  (16 kHz mono, 16-bit, 30 ms) to :class:`MicAudioSource`.
* :class:`MicAudioSource` turns each frame into a
  :class:`~thera.audio.endpointing.SpeechChunk` flag and yields them — the
  :class:`~thera.audio.endpointing.EndpointingController` (composed for real
  by ticket 18) owns *when* the utterance ends, then the unchanged
  plan/execute slice runs on the captured audio.
* :class:`MicCaptureService` loops: wait for speech onset (prime), then hand
  the source to the composition's voice entry. The service owns no turn
  policy of its own — silence is never dispatched, nothing is ever
  fabricated as speech.

Dependencies (B8, declared in ``backend/pyproject.toml`` ``[audio]``):
``sounddevice`` (PortAudio capture — the platform DSP tedium par excellence)
and ``webrtcvad`` (the Google WebRTC VAD — decisions over raw energy picks
need a real VAD). Both are behind the injectable seams below: tests drive
FAKE PCM frames through the real endpointing/pipeline path and never touch a
device (A2).

Degradation (A3): a missing import, a PortAudio-open or read failure, and a
misshapen frame are all *external* — labelled, never raised into app paths,
never fabricated as evidence. A reader failure mid-turn raises as data the
endpointing contract already shapes into ``SOURCE_FAILED`` (a hard stop, no
transcript); at prime time it retires the capture thread with one honest
line. The typed path is unaffected in every case.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterator, Protocol, assert_never

from thera.audio.endpointing import SpeechChunk
from thera.execution.pipeline import PipelineResult

logger = logging.getLogger(__name__)


class _RawInputStream(Protocol):
    """PortAudio raw stream surface the reader actually touches."""

    def read(self, frames: int) -> tuple[bytes, int]: ...
    def close(self) -> None: ...

#: Capture rate. One of the rates the WebRTC VAD explicitly supports.
DEFAULT_SAMPLE_RATE = 16000

#: Capture frame cadence: 30 ms — the largest frame faithfully classifiable
#: by the WebRTC VAD. **Design target, not measured** (A5): the latency the
#: endpointing floor fires at is bounded by ticket 09's targets, not by this
#: constant having been measured on real hardware.
FRAME_MS = 30

#: Bytes of one 30 ms 16-bit mono frame at 16 kHz (960 = 16000 × 2 × 0.030).
DEFAULT_FRAME_BYTES = int(DEFAULT_SAMPLE_RATE * 2 * (FRAME_MS / 1000))

#: Hard cap on one utterance's captured window, so a stream that is flagged
#: as speech forever (a noisy device, a stuck VAD) can never hold the
#: endpoint indefinitely. **Design target, not measured** (A5).
MAX_UTTERANCE_S = 30.0


class FrameReader(Protocol):
    """One capture frame seam.

    Returns the next PCM frame and **raises on failure**: a reader failure is
    external data (A3), and raising is what shapes it into the endpointing
    contract's ``SOURCE_FAILED`` (hard stop, no transcript) and into the
    prime-time retirement path — never a fabricated ``None`` end-of-speech.
    """

    def read_frame(self) -> bytes: ...


class SpeechFlags(Protocol):
    """The PCM frame → speech/silence/unclear decision.

    ``True`` speech, ``False`` verified silence, ``None`` unclear/corrupt —
    the same three-valued evidence a :class:`SpeechChunk` carries. The
    implementation owns its own failure handling: a VAD error is no evidence,
    never a raise into the capture loop (A3).
    """

    def classify(self, frame: bytes) -> bool | None: ...


class MicAudioSource:
    """One utterance's endpointed capture source.

    Implements the pipeline's ``EndpointedAudioSource``: ``prime`` consumes
    frames until the first speech flag (the turn's trigger), ``chunks``
    yields the following frames as VAD evidence while endpointing decides
    the turn end, and ``audio`` returns the captured PCM for the
    non-streaming STT blob seam.

    A misshapen frame (wrong size) is one unclear frame — no evidence, and
    still recorded audio, so the honest captured blob is never silently
    rewritten. The utterance window is capped at ``max_utterance_s`` so a
    permanently-speech-flagged stream cannot hold the endpoint hostage;
    hitting the cap ends the turn normally (``SOURCE_ENDED``) with the
    window captured so far.
    """

    def __init__(
        self,
        frames: FrameReader,
        flags: SpeechFlags,
        *,
        stop: threading.Event | None = None,
        frame_s: float = FRAME_MS / 1000,
        max_utterance_s: float = MAX_UTTERANCE_S,
    ) -> None:
        # Constructor misuse is the one fail-loud path (A4).
        if frame_s is None or not frame_s > 0.0 or frame_s != frame_s:
            raise ValueError(f"frame_s must be a positive number, got {frame_s!r}")
        if not max_utterance_s > 0.0 or max_utterance_s != max_utterance_s:
            raise ValueError(
                f"max_utterance_s must be a positive number, got {max_utterance_s!r}"
            )
        self._frames = frames
        self._flags = flags
        self._stop = stop if stop is not None else threading.Event()
        self._frame_s = float(frame_s)
        self._max_utterance_s = float(max_utterance_s)
        self._pcm: list[bytes] = []
        self._saw_speech = False
        self._last_flag: bool | None = None
        self._duration_s = 0.0
        self._failure: BaseException | None = None

    # -- prime ------------------------------------------------------------------

    def prime(self) -> bool:
        """Consume frames until the first speech flag.

        ``True`` — speech onset seen: the turn may begin. ``False`` — the
        stream failed (check :attr:`failure`), the service was stopped, the
        utterance window was capped, or the frames were silent/unclear all
        the way: **no evidence of speech was assembled, so no turn is
        dispatched** (never fabricated A3).
        """
        while True:
            if self._stop.is_set() or self._window_capped:
                return False
            try:
                frame = self._frames.read_frame()
            except Exception as exc:  # external failure; the caller decides
                self._failure = exc
                return False
            self._consume(frame)
            if self._saw_speech:
                return True

    # -- the pipeline's EndpointedAudioSource surface ---------------------------

    def chunks(self) -> Iterator[SpeechChunk]:
        """Yield the post-onset frames as VAD evidence.

        Reader failures propagate — the controller folds them into
        ``SOURCE_FAILED`` (a hard stop, never a transcript; ticket 09).
        The service stop event ends the stream (``SOURCE_ENDED``).
        """
        while not self._window_capped and not self._stop.is_set():
            frame = self._frames.read_frame()
            self._consume(frame)
            yield SpeechChunk(speech=self._last_flag, duration_s=self._frame_s)

    def audio(self) -> bytes:
        """The captured PCM for this utterance (the STT blob seam)."""
        return b"".join(self._pcm)

    @property
    def has_speech(self) -> bool:
        """True when at least one frame was classified speech.

        The gate against sending silence to the pipeline: an empty or
        unclear-only capture dispatches nothing.
        """
        return self._saw_speech

    @property
    def failure(self) -> BaseException | None:
        """The reader failure that ended priming, if any (external trouble)."""
        return self._failure

    # -- internals ---------------------------------------------------------------

    @property
    def _window_capped(self) -> bool:
        return self._duration_s >= self._max_utterance_s

    def _consume(self, frame: bytes) -> None:
        self._duration_s += self._frame_s
        self._pcm.append(frame)
        self._last_flag = self._flags.classify(frame)
        if self._last_flag is True:
            self._saw_speech = True


class WebRtcVadFlags:
    """The production :class:`SpeechFlags`: the Google WebRTC VAD.

    Construction performs the ``webrtcvad`` import and is wrapped by
    :func:`start_mic_capture`'s guard, so a missing ``audio`` extra surfaces
    as a labelled degradation, not a crash. ``classify`` never raises: a
    wrong-size frame or a VAD error is unclear — no evidence either way (A3;
    the VAD itself raises :class:`webrtcvad.Error` on those inputs, verified
    against the real library).
    """

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        frame_bytes: int = DEFAULT_FRAME_BYTES,
        aggressiveness: int = 3,
    ) -> None:
        import webrtcvad  # noqa: PLC0415 — the audio extra import

        self._vad = webrtcvad.Vad(aggressiveness)
        self._sample_rate = sample_rate
        self._frame_bytes = frame_bytes

    def classify(self, frame: bytes) -> bool | None:
        if not isinstance(frame, bytes) or len(frame) != self._frame_bytes:
            return None
        try:
            return self._vad.is_speech(frame, self._sample_rate)
        except Exception:  # corrupt/misshapen frames are unclear, never raises
            return None


class SoundDeviceFrameReader:
    """Real :class:`FrameReader` over a PortAudio capture stream.

    The stream opens lazily on the first read so that a voice-enabled boot
    performs no device I/O; the capture thread's first read is where a
    device-busy / permission-denied / missing-PortAudio failure surfaces.
    A failed read logs one honest line and re-raises: endpointing turns that
    failure into ``SOURCE_FAILED`` (hard stop), and the capture loop retires.

    Construction performs the ``sounddevice`` import (guarded by
    :func:`start_mic_capture`). Reopen is deliberately not automatic: the
    loop exits on failure and the user restarts the backend, so a flapping
    device cannot spin silently.
    """

    def __init__(
        self,
        *,
        log: Callable[[str], None],
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        frame_bytes: int = DEFAULT_FRAME_BYTES,
    ) -> None:
        import sounddevice  # noqa: PLC0415 — the audio extra import

        self._sounddevice = sounddevice  # the untyped audio-extra module
        self._log = log
        self._sample_rate = sample_rate
        self._frame_samples = frame_bytes // 2
        self._stream: _RawInputStream | None = None
        self._broken: BaseException | None = None
        self._log_open_failure: bool = True

    def read_frame(self) -> bytes:
        if self._broken is not None:
            # Already retired: fail fast, never re-log the same fault.
            raise self._broken
        try:
            stream = self._input_stream()
        except Exception as exc:
            # The lazy open already logged its one honest line (above, once);
            # retiring here must not add a duplicate read-failed line for the
            # same fault (runbook promise: one labelled line per attempt).
            self._broken = exc
            self._close()
            raise
        try:
            data, _overflowed = stream.read(self._frame_samples)
        except Exception as exc:
            self._broken = exc
            self._close()
            self._log(
                "voice capture: device read failed — "
                f"{_detail(exc, classify_capture_failure(exc))}"
            )
            raise
        return bytes(data)

    def _input_stream(self) -> _RawInputStream:
        if self._stream is not None:
            return self._stream
        try:
            stream = self._sounddevice.RawInputStream(
                samplerate=self._sample_rate,
                blocksize=self._frame_samples,
                dtype="int16",
                channels=1,
            )
            stream.start()
        except Exception as exc:
            if self._log_open_failure:
                self._log(
                    "voice capture: could not open audio input — "
                    f"{_detail(exc, classify_capture_failure(exc))}"
                )
                self._log_open_failure = False
            raise
        self._stream = stream
        return stream

    def _close(self) -> None:
        if self._stream is None:
            return
        try:
            self._stream.close()
        except Exception:  # even the close path must not mask the real fault
            pass
        self._stream = None


# ---------------------------------------------------------------------------
# Failure classification: a pure parse-policy decision (A4), tested as such
# with synthetic messages — the real PortAudio texts are opinions of libuv.
# ---------------------------------------------------------------------------


class CaptureCause(str, Enum):
    """Why voice capture is not possible (the labelled degradation kinds)."""

    #: The ``[audio]`` extra (sounddevice/webrtcvad) is not importable.
    AUDIO_EXTRA_MISSING = "audio-extra-missing"
    #: No input device is present / none reachable.
    NO_DEVICE = "no-device"
    #: The input device exists but is held by another process.
    DEVICE_BUSY = "device-busy"
    #: The device (or its backend) refused us.
    PERMISSION_DENIED = "permission-denied"
    #: Any other open/read failure.
    OPEN_FAILED = "open-failed"


def classify_capture_failure(exc: BaseException) -> CaptureCause:
    """Classify one capture failure from its message/text — parse-time policy.

    Matches the ticket's four labelled kinds plus the honest catch-all; a
    ``sounddevice`` import failure is the extra-missing case even though
    PortAudio raises ``OSError`` for the missing native library, so the
    degradation line can tell the user which install step to revisit.
    """
    if isinstance(exc, ImportError):
        return CaptureCause.AUDIO_EXTRA_MISSING
    text = str(exc).lower()
    if "busy" in text:
        return CaptureCause.DEVICE_BUSY
    if "denied" in text or "permission" in text:
        return CaptureCause.PERMISSION_DENIED
    if "unavailable" in text or "not found" in text or "no default" in text:
        return CaptureCause.NO_DEVICE
    return CaptureCause.OPEN_FAILED


def _detail(exc: BaseException, cause: CaptureCause) -> str:
    return f"{cause.value}: {exc}"


# ---------------------------------------------------------------------------
# Tagged union (B3): capture start
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MicCaptureStarted:
    """The capture loop was started on its own thread (seam-injected)."""

    service: "MicCaptureService"


@dataclass(frozen=True)
class MicCaptureDegraded:
    """Voice capture unavailable; the typed path is fully functional."""

    cause: CaptureCause
    reason: str


CaptureStart = MicCaptureStarted | MicCaptureDegraded


@dataclass(frozen=True)
class SpeechTurnDispatched:
    """A speech turn ran through the real endpointing → pipeline slice."""

    source: "MicAudioSource"
    result: "PipelineResult"


@dataclass(frozen=True)
class SilenceTurn:
    """No speech onset: nothing was dispatched, nothing fabricated."""

    reason: str


@dataclass(frozen=True)
class CaptureEnded:
    """The reader failed or the service was stopped; the thread retires."""

    reason: str


CaptureTurn = SpeechTurnDispatched | SilenceTurn | CaptureEnded


class MicCaptureService:
    """The always-on capture loop, off the protocol thread's critical path.

    The loop body is the settled ticket-09 slice, untouched: wait for the
    first speech frame, then let the pipeline's endpointing decide when the
    utterance ends, then the plan/execute slice runs on the captured audio.
    Thread model: one loop runs on its own (daemon) thread, started by
    :class:`start_mic_capture`; ``run_turn`` is the deterministic unit tests
    drive directly.

    A reader failure retires the loop (one honest line) — the typed path
    carries on. A stop request ends the loop after the current turn; the
    service never blocks the caller and never spawns turns by itself.
    """

    def __init__(
        self,
        *,
        on_turn: Callable[[MicAudioSource], "PipelineResult"],
        frames: FrameReader,
        flags: SpeechFlags,
        log: Callable[[str], None],
        stop: threading.Event | None = None,
        max_utterance_s: float = MAX_UTTERANCE_S,
    ) -> None:
        if not callable(on_turn):
            raise ValueError(f"on_turn must be callable, got {type(on_turn).__name__}")
        if not callable(log):
            raise ValueError(f"log must be callable, got {type(log).__name__}")
        self._on_turn = on_turn
        self._frames = frames
        self._flags = flags
        self._log = log
        self._stop = stop if stop is not None else threading.Event()
        self._max_utterance_s = max_utterance_s
        self.turns = 0

    def stop(self) -> None:
        """Ask the loop to finish after the current turn (idempotent)."""
        self._stop.set()

    def start(self, thread_starter: Callable[[Callable[[], None]], None]) -> None:
        """Start :meth:`run_forever` on the caller-provider thread seam."""
        thread_starter(self.run_forever)

    def run_forever(self) -> None:
        """The loop body of the capture thread; returns only on stop/failure."""
        while not self._stop.is_set():
            match self.run_turn():
                case CaptureEnded(reason=reason):
                    self._log(
                        f"voice capture: {reason}; capture loop retiring — "
                        "the typed path is fully functional"
                    )
                    return
                case SilenceTurn():
                    continue
                case SpeechTurnDispatched():
                    continue
                case _ as unreachable:
                    assert_never(unreachable)

    def run_turn(self) -> CaptureTurn:
        """One wait-for-onset + endpointed-turn pass (deterministic unit).

        ``SilenceTurn`` for quiet/unclear windows (nothing dispatched —
        silence is never fabricated into a goal), ``SpeechTurnDispatched``
        when the endpointed turn actually ran, ``CaptureEnded`` when the
        reader failed or the service stopped.
        """
        source = MicAudioSource(
            self._frames,
            self._flags,
            stop=self._stop,
            max_utterance_s=self._max_utterance_s,
        )
        if not source.prime():
            if source.failure is not None:
                return CaptureEnded(
                    reason=f"audio stream failed ({source.failure})"
                )
            if self._stop.is_set():
                return CaptureEnded(reason="stopped")
            return SilenceTurn(
                reason="utterance window elapsed without speech onset"
            )
        result = self._on_turn(source)
        self.turns += 1
        return SpeechTurnDispatched(source=source, result=result)


def _default_thread_starter(run: Callable[[], None]) -> None:
    # Production: the loop leaves the boot thread immediately; the sidecar's
    # stdin protocol thread never blocks on audio.
    threading.Thread(target=run, name="thera-voice-capture", daemon=True).start()


def start_mic_capture(
    *,
    on_turn: Callable[[MicAudioSource], "PipelineResult"],
    frames: FrameReader | None = None,
    flags: SpeechFlags | None = None,
    thread_starter: Callable[[Callable[[], None]], None] | None = None,
    log: Callable[[str], None],
) -> CaptureStart:
    """Build and start the real capture front-end around the injected seams.

    ``None`` seams select the real device defaults (``sounddevice`` capture,
    ``webrtcvad`` flags; imports deferred to here). Any unavailable machine
    seam degrades to :class:`MicCaptureDegraded` with the cause classified:
    the boot note then names the exact labelled kind and the typed path runs
    unchanged. Never raises out of the seam (A3).
    """
    log = _check_callable(log, "log")
    try:
        frame_reader = frames if frames is not None else SoundDeviceFrameReader(log=log)
        speech_flags = flags if flags is not None else WebRtcVadFlags()
    except Exception as exc:
        cause = classify_capture_failure(exc)
        logger.warning("voice capture: %s: %s", cause.value, exc)
        return MicCaptureDegraded(
            cause=cause, reason=_detail(exc, cause)
        )
    service = MicCaptureService(
        on_turn=on_turn,
        frames=frame_reader,
        flags=speech_flags,
        log=log,
    )
    starter = thread_starter if thread_starter is not None else _default_thread_starter
    service.start(starter)
    return MicCaptureStarted(service=service)


def _check_callable(value: Callable[[str], None], label: str) -> Callable[[str], None]:
    if not callable(value):
        raise ValueError(f"{label} must be callable, got {type(value).__name__}")
    return value


__all__ = [
    "CaptureCause",
    "CaptureStart",
    "CaptureTurn",
    "DEFAULT_FRAME_BYTES",
    "DEFAULT_SAMPLE_RATE",
    "FRAME_MS",
    "FrameReader",
    "MAX_UTTERANCE_S",
    "MicAudioSource",
    "MicCaptureDegraded",
    "MicCaptureService",
    "MicCaptureStarted",
    "SilenceTurn",
    "SoundDeviceFrameReader",
    "SpeechFlags",
    "SpeechTurnDispatched",
    "WebRtcVadFlags",
    "classify_capture_failure",
    "start_mic_capture",
]
