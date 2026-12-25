"""Endpointing — local VAD floor + hosted semantic classifier accelerator.

Settled design (`.scratch/thera/open-questions.md`, 2026-10-14): the local VAD
is the **hard endpoint**, the hosted classifier is only a **timing
accelerator**. Concretely:

* :class:`SilenceVad` accumulates *verified* silence from injected speech /
  silence flags. It owns the floor and is the endpoint authority: at the floor
  the endpoint fires unconditionally, without consulting the classifier.
* :class:`EndpointingController` owns the timing policy. The classifier may
  pull the endpoint in at ``accelerator_s`` (~350ms of silence, a design
  target) when the latest partial transcript is complete. A not-complete,
  dead, or degraded classifier never accelerates and never suppresses the
  floor — it simply leaves the endpoint at the VAD floor.
* Classifier evidence alone is inert: an endpoint decision is only emitted
  while consuming an audio chunk, and only after the VAD has accumulated the
  accelerator floor. This is what prevents a half-sentence pause from ending
  the turn (classifier-only endpointing was rejected for exactly that).
* :meth:`EndpointingController.run` also fires on source exhaustion and source
  failure, so every way an audio stream can stop produces a hard endpoint
  instead of a hang. Those reasons are reported honestly; they are stream
  facts, not semantic judgements.

Latency numbers here are **design targets, not measurements**:

* VAD floor: ``DEFAULT_VAD_FLOOR_S`` (~400ms silence).
* Accelerator: ``DEFAULT_ACCELERATOR_SILENCE_S`` (~350ms silence — 50ms of
  acceleration in the current defaults).
* Hosted classifier call: ~40ms/chunk is the vendor-facing design target; this
  module makes no measured-latency claim.

VAD honesty: this is a **decision-based** VAD. Each :class:`SpeechChunk`
carries a speech / silence / unclear flag produced by the capture front-end
(a real energy or WebRTC/silero adapter belongs there and is the one piece a
desktop session must add). The silence-accumulation policy, the floor, the
accelerator, and every failure path are real and covered by injected feeds;
no microphone or PCM analysis is exercised here. An *unclear* chunk is no
evidence: it neither adds silence nor resets it. Corrupt durations are
likewise discarded rather than guessed at. A frame that is not a
:class:`SpeechChunk` at all is unrecognized and equally no evidence — a bad
frame is a bad frame, not a dead source, and it can never raise out of the
endpointing or pipeline path.

Threading/blocking note: ``observe_partial`` is the only classifier call site.
Feed partials from the STT consumer, not from the audio-chunk loop — the
hard-endpoint path (``feed_chunk`` / ``run``) never calls the classifier, so a
slow or dead classifier can never gate the floor. The ticket-03 client's
2-second hard cap bounds a call, and every exception/degradation is swallowed
as no evidence.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Iterable, Protocol

logger = logging.getLogger(__name__)

#: Local VAD floor: accumulated silence at which the hard endpoint fires.
#: A design target (the settled ~400ms), not a measured number.
DEFAULT_VAD_FLOOR_S = 0.400

#: Silence at which classifier completeness may accelerate the endpoint.
#: A design target (the settled ~350ms); must stay below the VAD floor.
DEFAULT_ACCELERATOR_SILENCE_S = 0.350

#: Accumulating float frame durations can land a hair under the threshold
#: (e.g. eight 50ms frames summing to 0.39999999999999997). This is numerical
#: tolerance, not invented silence: it is nine orders of magnitude below one
#: VAD frame.
_FLOAT_EPSILON_S = 1e-9


class EndpointReason(str, Enum):
    """Why an endpoint decision fired."""

    #: The VAD floor was reached. The hard, classifier-independent endpoint.
    VAD_FLOOR = "vad_floor"
    #: Strong classifier evidence arrived at/after the accelerator silence
    #: threshold, before the floor.
    CLASSIFIER = "classifier"
    #: The audio source ended normally; no more speech can arrive.
    SOURCE_ENDED = "source_ended"
    #: The audio source raised; no more speech can arrive.
    SOURCE_FAILED = "source_failed"


@dataclass(frozen=True)
class SpeechChunk:
    """One VAD frame from the capture front-end.

    ``speech`` is the front-end's decision:

    * ``True`` — speech (resets silence, clears stale classifier evidence);
    * ``False`` — verified silence (accumulates toward the floor);
    * ``None`` — unclear / corrupt (no evidence: adds no silence, resets
      nothing).

    ``duration_s`` is the frame duration when the source knows it. When it is
    omitted, the injected clock measures the gap since the previous chunk.
    A corrupt duration (negative, non-finite, non-numeric) is treated as no
    evidence rather than clamped or guessed.
    """

    speech: bool | None
    duration_s: float | None = None


@dataclass(frozen=True)
class EndpointDecision:
    """One endpoint check. ``fired`` is final once True.

    ``classifier_evidence`` is telemetry, not authority: ``True`` means a
    positive completeness verdict, ``False`` means the client said "not
    complete" *or* degraded to False (the frozen contract conflates the two),
    and ``None`` means the classifier was not consulted, was unavailable, or
    returned something that was not a bool. Only ``True`` can accelerate, and
    only through the VAD's accelerator threshold.
    """

    fired: bool
    reason: EndpointReason | None = None
    silence_s: float = 0.0
    classifier_evidence: bool | None = None
    detail: str | None = None

    @property
    def accelerated(self) -> bool:
        """True only when strong classifier evidence pulled the endpoint in."""
        return self.reason is EndpointReason.CLASSIFIER


class AudioChunkSource(Protocol):
    """The minimum ``run`` needs: an iterable of VAD frames."""

    def chunks(self) -> Iterable[SpeechChunk]: ...


class EndpointedAudioSource(AudioChunkSource, Protocol):
    """Audio capture seam passed to the pipeline's endpointing trigger.

    ``chunks`` decides *when* the utterance ends; ``audio`` returns the PCM
    captured for that utterance, which the existing non-streaming STT seam
    still consumes as a blob.
    """

    def audio(self) -> bytes: ...


class CompletenessClassifier(Protocol):
    """The frozen-contract slice endpointing consumes (ticket 03)."""

    def is_complete(self, partial_transcript: str) -> bool: ...


class SilenceVad:
    """Accumulate verified silence from injected VAD frames.

    This is the hard-endpoint authority. It does not know about classifiers,
    transcripts, or sources; callers check :attr:`floor_reached`.
    """

    def __init__(
        self,
        floor_s: float = DEFAULT_VAD_FLOOR_S,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # Constructor misuse is the one fail-loud path.
        if not _valid_number(floor_s) or float(floor_s) <= 0.0:
            raise ValueError(f"floor_s must be a finite number > 0, got {floor_s!r}")
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")

        self.floor_s = float(floor_s)
        self._clock = clock
        self._silence_s = 0.0
        self._last_chunk_at: float | None = None

    @property
    def silence_s(self) -> float:
        """Verified silence accumulated since the last speech frame."""
        return self._silence_s

    @property
    def floor_reached(self) -> bool:
        return self._silence_s + _FLOAT_EPSILON_S >= self.floor_s

    def reset(self) -> None:
        self._silence_s = 0.0
        self._last_chunk_at = None

    def observe(self, chunk: SpeechChunk) -> float:
        """Apply one frame and return the updated verified-silence total.

        A misshapen frame (not a :class:`SpeechChunk` at all) is one bad frame,
        not a dead source: it is no evidence, it neither adds silence nor
        resets it, and the stream keeps accumulating toward the floor.
        """
        now = self._clock()
        previous_at = self._last_chunk_at
        self._last_chunk_at = now

        if not isinstance(chunk, SpeechChunk):
            logger.warning("endpointing: ignoring unrecognized VAD frame %r", chunk)
            return self._silence_s

        if chunk.speech is True:
            self._silence_s = 0.0
        elif chunk.speech is False:
            duration = self._duration(chunk, now, previous_at)
            if duration is not None:
                self._silence_s += duration
        elif chunk.speech is None:
            # Unclear data claims nothing: do not fabricate silence or speech.
            return self._silence_s
        else:
            logger.warning(
                "endpointing: ignoring VAD chunk with non-boolean speech flag %r",
                chunk.speech,
            )
            return self._silence_s
        return self._silence_s

    def _duration(
        self, chunk: SpeechChunk, now: float, previous_at: float | None
    ) -> float | None:
        raw = chunk.duration_s
        if raw is not None:
            if not _valid_number(raw) or float(raw) < 0.0:
                logger.warning(
                    "endpointing: ignoring corrupt chunk duration %r", raw
                )
                return None
            return float(raw)
        if previous_at is None:
            # Nothing to measure the first frame against; do not invent one.
            return 0.0
        return max(now - previous_at, 0.0)


class EndpointingController:
    """VAD-authoritative endpointing with an optional classifier accelerator.

    Parameters
    ----------
    classifier:
        Optional ticket-03 client (anything with ``is_complete(partial)``).
        ``None`` means VAD-floor-only endpointing: conservative and
        classifier-free.
    floor_s:
        Hard-endpoint silence floor (default :data:`DEFAULT_VAD_FLOOR_S`).
    accelerator_s:
        Silence threshold at which positive classifier evidence may fire the
        endpoint early (default :data:`DEFAULT_ACCELERATOR_SILENCE_S`).
        Must be non-negative and strictly below ``floor_s``.
    clock:
        Injectable monotonic clock. Used only to measure chunk gaps when a
        source omits ``duration_s``; tests advance it explicitly.

    Constructor misuse raises ``ValueError``. Data problems (unclear frames,
    corrupt durations, classifier failures) never raise: they are no evidence.
    """

    def __init__(
        self,
        classifier: CompletenessClassifier | None = None,
        *,
        floor_s: float = DEFAULT_VAD_FLOOR_S,
        accelerator_s: float = DEFAULT_ACCELERATOR_SILENCE_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not _valid_number(accelerator_s) or float(accelerator_s) < 0.0:
            raise ValueError(
                f"accelerator_s must be a finite number >= 0, got {accelerator_s!r}"
            )
        if not _valid_number(floor_s) or float(floor_s) <= 0.0:
            raise ValueError(f"floor_s must be a finite number > 0, got {floor_s!r}")
        if float(accelerator_s) >= float(floor_s):
            raise ValueError(
                "accelerator_s must be below floor_s so the VAD floor remains "
                f"the hard endpoint, got accelerator_s={accelerator_s!r} "
                f"floor_s={floor_s!r}"
            )
        if classifier is not None and not callable(
            getattr(classifier, "is_complete", None)
        ):
            raise ValueError(
                "classifier must provide is_complete(partial_transcript), "
                f"got {type(classifier).__name__}"
            )
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")

        self._classifier = classifier
        self.accelerator_s = float(accelerator_s)
        self._vad = SilenceVad(floor_s=floor_s, clock=clock)
        self._evidence: bool | None = None
        self._fired: EndpointDecision | None = None

    # -- state -------------------------------------------------------------

    @property
    def silence_s(self) -> float:
        return self._vad.silence_s

    @property
    def floor_s(self) -> float:
        return self._vad.floor_s

    @property
    def fired(self) -> EndpointDecision | None:
        """The committed decision, or ``None`` before the endpoint."""
        return self._fired

    def reset(self) -> None:
        """Start a new turn: clears silence, classifier evidence, and terminal state."""
        self._vad.reset()
        self._evidence = None
        self._fired = None

    def reconfigure(self, classifier: CompletenessClassifier | None) -> None:
        """Swap the accelerator classifier in place (ticket 27 apply-keys).

        NEXT-PARTIAL semantics: an ``observe_partial`` call already past its
        entry checks keeps the classifier it read; the swap is what the next
        partial — and so the next turn's accelerator — picks up. Silence,
        evidence and the committed decision are untouched: a key change never
        re-decides a turn that already ended.
        """
        if classifier is not None and not callable(
            getattr(classifier, "is_complete", None)
        ):
            raise ValueError(
                "classifier must provide is_complete(partial_transcript), "
                f"got {type(classifier).__name__}"
            )
        self._classifier = classifier

    # -- inputs ------------------------------------------------------------

    def observe_partial(self, partial_transcript: str) -> bool | None:
        """Offer the latest STT partial to the classifier; return its evidence.

        Called as partials arrive. An empty/blank partial is no evidence and
        is not sent to the classifier. Any exception (timeout, dead
        transport, missing key) and any non-bool answer is recorded as no
        evidence — the VAD floor is unaffected. After the endpoint this is a
        no-op: a committed turn is not re-decided.

        This is the only place the classifier is called. Feed it from the STT
        consumer, never from the audio-chunk loop.
        """
        if self._fired is not None:
            return None
        text = partial_transcript.strip()
        if not text:
            self._evidence = None
            return None

        if self._classifier is None:
            self._evidence = None
            return None

        try:
            verdict = self._classifier.is_complete(text)
        except Exception as exc:  # classifier failure is no evidence, never a raise
            logger.warning("endpointing: classifier degraded: %s", exc)
            self._evidence = None
            return None

        # Require an explicit bool: truthy data is not a completeness verdict.
        if verdict is True:
            self._evidence = True
        elif verdict is False:
            self._evidence = False
        else:
            logger.warning(
                "endpointing: classifier returned non-bool verdict %r", verdict
            )
            self._evidence = None
        return self._evidence

    def feed_chunk(self, chunk: SpeechChunk) -> EndpointDecision:
        """Advance the VAD by one frame and return the endpoint decision.

        The floor check runs first and never consults the classifier. Positive
        evidence can only fire at/after ``accelerator_s`` and only below the
        floor. Speech frames clear stale evidence so a completed earlier
        sentence cannot accelerate the next one.
        """
        if self._fired is not None:
            return self._fired

        # Read the flag defensively: a misshapen frame is no evidence, not a
        # reason for endpointing (or the pipeline) to raise.
        is_speech = isinstance(chunk, SpeechChunk) and chunk.speech is True
        silence_s = self._vad.observe(chunk)
        if is_speech:
            self._evidence = None

        if self._vad.floor_reached:
            return self._fire(EndpointReason.VAD_FLOOR)
        if (
            silence_s + _FLOAT_EPSILON_S >= self.accelerator_s
            and self._evidence is True
        ):
            return self._fire(EndpointReason.CLASSIFIER)
        return EndpointDecision(
            fired=False,
            silence_s=silence_s,
            classifier_evidence=self._evidence,
        )

    def run(self, source: AudioChunkSource) -> EndpointDecision:
        """Consume ``source.chunks()`` until an endpoint fires.

        Starts a fresh turn (``reset``) so one controller can serve many
        utterances. Exhausting the source fires ``SOURCE_ENDED``; a source
        exception fires ``SOURCE_FAILED``. Neither path depends on the
        classifier, so a dead classifier cannot leave the caller hanging.
        """
        self.reset()
        try:
            iterator = iter(source.chunks())
        except Exception as exc:
            return self._source_failed(exc)

        while True:
            try:
                chunk = next(iterator)
            except StopIteration:
                return self._fire(EndpointReason.SOURCE_ENDED)
            except Exception as exc:
                return self._source_failed(exc)

            # Deliberately outside the source try/except: a bug in endpointing
            # itself must not be misreported as a dead microphone.
            decision = self.feed_chunk(chunk)
            if decision.fired:
                return decision

    # -- internals ---------------------------------------------------------

    def _source_failed(self, exc: Exception) -> EndpointDecision:
        logger.warning("endpointing: audio source failed: %s", exc)
        return self._fire(
            EndpointReason.SOURCE_FAILED,
            detail=f"audio source failed: {exc}",
        )

    def _fire(
        self, reason: EndpointReason, *, detail: str | None = None
    ) -> EndpointDecision:
        self._fired = EndpointDecision(
            fired=True,
            reason=reason,
            silence_s=self._vad.silence_s,
            classifier_evidence=self._evidence,
            detail=detail,
        )
        return self._fired


def _valid_number(value: object) -> bool:
    """Finite int/float, excluding bool (a bool is not a duration)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


__all__ = [
    "AudioChunkSource",
    "CompletenessClassifier",
    "DEFAULT_ACCELERATOR_SILENCE_S",
    "DEFAULT_VAD_FLOOR_S",
    "EndpointDecision",
    "EndpointReason",
    "EndpointedAudioSource",
    "EndpointingController",
    "SilenceVad",
    "SpeechChunk",
]
