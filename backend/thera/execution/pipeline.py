"""Vertical slice orchestration (ticket 1).

Wire-up: transcript -> Tier-1 plan -> execute -> HUD events, with the three
latency instruments the ticket exists to measure:

  * `stt`           — audio bytes to committed transcript
  * `tier1_planning`— transcript to validated ActionSequence
  * `first_action`  — request start to the first step reaching the OSController

Everything is injected (STT, planner, executor, emit, log), so the whole slice
runs with fakes. Tier 2, memory, grounding, and the HUD UI are out of scope:
failures are reported, not repaired, and HUD events are handed to `emit`.

Ticket 15: the same slice also feeds an optional `ChatLog` (chat/audit record
stream) at each decision point — transcript, plan, every completed step, and
the turn verdict. The log is optional so the slice still runs without a HUD
transport, and a dead transport can never change what the turn did.

Trigger model (ticket 09): `handle_audio_source` is the default voice path —
the injected `EndpointingController` (local VAD floor + classifier accelerator)
decides when the utterance is over, then the existing STT -> plan -> execute
slice runs on the captured audio. `handle_utterance` remains the manual /
push-to-talk-release fallback for callers that already hold a complete blob;
it is unchanged, so no existing flow breaks. The current non-streaming Parakeet
seam yields no partials, so `handle_audio_source` exercises the VAD floor; the
classifier accelerator is wired at the `EndpointingController` seam and tested
there until streaming STT feeds it partials.

Barge-in (ticket 10): when a `BargeInController` is injected, each execution is
bracketed by its lifecycle. An `Abort` kills the current step and stops the
sequence with partial results intact (no undo); a `Steer` does the same and
then replans from the barge-in transcript on this thread. `Enqueue` and
`Ignore` never interrupt. The audio/STT side calls `barge_in.observe(text)`;
this module owns the synchronous replan and HUD events.

Pre-warming (ticket 16): when a `WarmService` is injected, a planned sequence's
window-bearing steps are handed to it after the confidence gate and before
dispatch. `observe_sequence` only *schedules* CDP/AX warming (the work runs on
the service's spawn seam), so it never delays or fails the action path; a warm
failure is recorded by the service, not surfaced here.

Deferred Queue (ticket 11): when a `DeferredQueue` is injected, the same
execution bracket also arms the queue. A goal enqueued during the sequence is
invoked FIFO after the sequence (including aborts/steers) finishes; drained
results ride along in `PipelineResult.drained`, with their own HUD events and
latency records. A goal that fails planning does not wedge the queue — the
next pending goal still runs.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, replace
from typing import Callable, Protocol, assert_never

from thera.audio.endpointing import (
    EndpointDecision,
    EndpointReason,
    EndpointedAudioSource,
    EndpointingController,
)
from thera.chatlog import ChatLog
from thera.contracts import ActionSequence, HudEvent, HudState, StepResult
from thera.execution.executor import ExecutionReport, Executor
from thera.grounding.warm import WarmSink
from thera.interrupts.barge_in import (
    Abort,
    BargeInController,
    StoppingDecision,
    Steer,
)
from thera.latency import LatencyBreakdown, LogRecord, emit_latency
from thera.queue.deferred import DeferredQueue, Dequeued, NothingQueued


class _STT(Protocol):
    def transcribe(self, audio: bytes) -> str: ...


class _Planner(Protocol):
    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence: ...


Emit = Callable[[HudEvent], None]
Log = Callable[[LogRecord], None]


@dataclass(frozen=True)
class PipelineResult:
    transcript: str
    sequence: ActionSequence
    results: list[StepResult]
    succeeded: bool
    latency: LatencyBreakdown
    error: str | None = None
    #: Set only when the turn arrived through `handle_audio_source`. `None`
    #: means a manual/push-to-talk-release utterance (no endpointing decision).
    endpoint: EndpointDecision | None = None
    #: The abort/steer decision that changed this turn (ticket 10), or None.
    #: Enqueue/ignore decisions are not terminal and are reported through the
    #: barge-in controller's queue seam/telemetry instead.
    interrupt: StoppingDecision | None = None
    #: Goals auto-invoked after this turn from the ticket-11 Deferred Queue,
    #: in FIFO order. Empty when no queue is attached or nothing was queued.
    drained: tuple["PipelineResult", ...] = ()


@dataclass(frozen=True)
class _TurnOutcome:
    """One plan -> execute pass. A steer starts another pass."""

    sequence: ActionSequence
    results: list[StepResult]
    succeeded: bool
    error: str | None
    planning_ms: float
    first_action_ms: float | None
    interrupt: StoppingDecision | None
    aborted: bool


#: Safety cap: a classifier stuck on `steer` must not replan forever. Five
#: replans is far beyond any real mid-flight correction chain.
MAX_STEER_REPLANS = 5


#: Below this sequence confidence the pipeline does not dispatch. Provisional
#: placeholder matching the RFC's abort/steer value (open-questions.md P0 #1);
#: Tier 2 escalation replaces the hard stop when ticket 06 lands.
DEFAULT_MIN_CONFIDENCE = 0.70


class Pipeline:
    """The thinnest end-to-end path: one utterance, its sequence(s), one report."""

    def __init__(
        self,
        stt: _STT,
        planner: _Planner,
        executor: Executor,
        emit: Emit | None = None,
        log: Log | None = None,
        pc_profile: dict | None = None,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        endpointing: EndpointingController | None = None,
        barge_in: BargeInController | None = None,
        warm: WarmSink | None = None,
        chat: ChatLog | None = None,
        deferred_queue: DeferredQueue | None = None,
    ) -> None:
        if endpointing is not None and not callable(getattr(endpointing, "run", None)):
            raise ValueError(
                "endpointing must provide run(source), "
                f"got {type(endpointing).__name__}"
            )
        if warm is not None and not callable(getattr(warm, "observe_sequence", None)):
            raise ValueError(
                "warm must provide observe_sequence(sequence), "
                f"got {type(warm).__name__}"
            )
        if deferred_queue is not None:
            for method in ("sequence_started", "sequence_finished", "take_pending"):
                if not callable(getattr(deferred_queue, method, None)):
                    raise ValueError(
                        "deferred_queue must provide "
                        "sequence_started/sequence_finished/take_pending; "
                        f"{type(deferred_queue).__name__} has no {method}"
                    )
        if barge_in is not None:
            if not callable(getattr(barge_in, "observe", None)):
                raise ValueError(
                    "barge_in must provide observe(transcript), "
                    f"got {type(barge_in).__name__}"
                )
            if getattr(executor, "abort_token", None) is not barge_in.abort_token:
                raise ValueError(
                    "barge_in requires the executor to share its abort latch: "
                    "Executor(controller, abort_token=barge_in.abort_token)"
                )
        self._stt = stt
        self._planner = planner
        self._executor = executor
        self._emit = emit or (lambda _event: None)
        self._log = log
        self._pc_profile = pc_profile
        self._min_confidence = min_confidence
        self._barge_in = barge_in
        self._deferred_queue = deferred_queue
        # VAD-floor-only by default: conservative and classifier-free. Inject a
        # controller with a classifier to enable the early-fire accelerator.
        self._endpointing = (
            endpointing if endpointing is not None else EndpointingController()
        )
        self._warm = warm
        # Ticket 15: the addressable chat/audit record stream. Optional so the
        # slice still runs (and every existing test still holds) without it.
        self._chat = chat

    # -- public API --------------------------------------------------------

    def reconfigure(
        self,
        *,
        stt: _STT | None = None,
        planner: _Planner | None = None,
    ) -> None:
        """Swap a live STT/planner client in place (ticket 27 apply-keys).

        Replaces only the provided collaborator; the other is left untouched.
        ``None`` for both does nothing but still validates the (absent) values.

        NEXT-TURN semantics: a turn already inside ``handle_transcript`` keeps
        the client it read — ``handle_utterance``/``handle_transcript`` resolve ``self._stt``/``self._planner`` at the
        point of use, so a client swapped mid-request would split one turn
        across two provider keys. That is deliberate: never swap a client
        mid-request. A client installed after the current turn finishes is
        what the next turn picks up.
        """
        if stt is not None and not callable(getattr(stt, "transcribe", None)):
            raise ValueError(
                "stt must provide transcribe(audio), "
                f"got {type(stt).__name__}"
            )
        if planner is not None and not callable(getattr(planner, "plan", None)):
            raise ValueError(
                "planner must provide plan(transcript, pc_profile), "
                f"got {type(planner).__name__}"
            )
        if stt is not None:
            self._stt = stt
        if planner is not None:
            self._planner = planner

    def handle_audio_source(self, source: EndpointedAudioSource) -> PipelineResult:
        """Default voice trigger: endpointing decides *when* the turn ends.

        Consumes the source's VAD frames through the injected
        `EndpointingController` (hard VAD floor, classifier accelerated), then
        runs the unchanged STT -> plan -> execute slice on the audio captured
        for that utterance. The endpoint decision is attached to the result.

        Endpointing latency is deliberately not folded into `LatencyBreakdown`:
        that breakdown still measures the transcript -> action budget, exactly
        as `handle_utterance` always has.

        A failed audio source is a **hard stop, not a transcript**: the endpoint
        still fires (the caller never hangs), but the captured fragment is not
        sent to STT/planning — acting on truncated speech would be worse than
        doing nothing. An audio-retrieval failure after a clean endpoint is
        handled the same way (HUD `stopped`). The endpoint decision is attached
        to the result in every case.
        """
        endpoint = self._endpointing.run(source)
        capture_start = time.perf_counter()

        if endpoint.reason is EndpointReason.SOURCE_FAILED:
            detail = endpoint.detail or "audio source failed during the utterance"
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            return PipelineResult(
                transcript="",
                sequence=ActionSequence(steps=[]),
                results=[],
                succeeded=False,
                latency=LatencyBreakdown(
                    stt_ms=0.0,
                    planning_ms=0.0,
                    first_action_ms=None,
                    total_ms=(time.perf_counter() - capture_start) * 1000.0,
                ),
                error=detail,
                endpoint=endpoint,
            )

        try:
            audio = source.audio()
        except Exception as exc:
            capture_ms = (time.perf_counter() - capture_start) * 1000.0
            self._emit_latency("audio_capture", capture_ms, error=type(exc).__name__)
            self._emit(HudEvent(state=HudState.STOPPED, detail=str(exc)))
            self._record_verdict(False, str(exc))
            return PipelineResult(
                transcript="",
                sequence=ActionSequence(steps=[]),
                results=[],
                succeeded=False,
                latency=LatencyBreakdown(
                    stt_ms=0.0,
                    planning_ms=0.0,
                    first_action_ms=None,
                    total_ms=(time.perf_counter() - capture_start) * 1000.0,
                ),
                error=str(exc),
                endpoint=endpoint,
            )

        return replace(self.handle_utterance(audio), endpoint=endpoint)

    def handle_utterance(self, audio: bytes) -> PipelineResult:
        request_start = time.perf_counter()

        # 1. STT -----------------------------------------------------------
        # A failure here is reported like a planner failure — STOPPED HUD
        # event + PipelineResult — instead of escaping the boundary.
        stt_start = time.perf_counter()
        try:
            transcript = self._stt.transcribe(audio)
        except Exception as exc:
            stt_ms = (time.perf_counter() - stt_start) * 1000.0
            self._emit_latency("stt", stt_ms, error=type(exc).__name__)
            # No escalation in ticket 1: report and stop.
            self._emit(HudEvent(state=HudState.STOPPED, detail=str(exc)))
            self._record_verdict(False, str(exc))
            return self._drain(
                PipelineResult(
                    transcript="",
                    sequence=ActionSequence(steps=[]),
                    results=[],
                    succeeded=False,
                    latency=LatencyBreakdown(
                        stt_ms=stt_ms,
                        planning_ms=0.0,
                        first_action_ms=None,
                        total_ms=(time.perf_counter() - request_start) * 1000.0,
                    ),
                    error=str(exc),
                )
            )
        stt_ms = (time.perf_counter() - stt_start) * 1000.0
        self._emit_latency("stt", stt_ms)

        # Silence or a partial-only stream must never reach the planner: the
        # Tier-1 prompt permits best-guess actions, so an empty transcript
        # could trigger an OS action on noise.
        if not transcript.strip():
            detail = "no committed transcript — nothing to plan"
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            return self._drain(
                PipelineResult(
                    transcript=transcript,
                    sequence=ActionSequence(steps=[]),
                    results=[],
                    succeeded=False,
                    latency=LatencyBreakdown(
                        stt_ms=stt_ms,
                        planning_ms=0.0,
                        first_action_ms=None,
                        total_ms=(time.perf_counter() - request_start) * 1000.0,
                    ),
                    error=detail,
                )
            )

        return self._drain(
            self._run_transcript(transcript, request_start, stt_ms)
        )

    def handle_transcript(self, transcript: str) -> PipelineResult:
        """Invoke a goal that already exists as text (queued drain / typed input).

        Queued goals arrive as transcripts, not audio, so this is the entry
        point the Deferred Queue drain uses. It shares the whole plan/execute
        path and HUD events with :meth:`handle_utterance`; only STT is skipped
        (its latency is reported as zero).
        """
        request_start = time.perf_counter()
        text = transcript if isinstance(transcript, str) else ""
        if not text.strip():
            detail = "no committed transcript — nothing to plan"
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            # ticket 15: the typed path closes with its own verdict record
            # exactly like the audio path (`handle_utterance`) does.
            self._record_verdict(False, detail)
            return self._drain(
                PipelineResult(
                    transcript=text,
                    sequence=ActionSequence(steps=[]),
                    results=[],
                    succeeded=False,
                    latency=LatencyBreakdown(
                        stt_ms=0.0,
                        planning_ms=0.0,
                        first_action_ms=None,
                        total_ms=(time.perf_counter() - request_start) * 1000.0,
                    ),
                    error=detail,
                )
            )
        return self._drain(self._run_transcript(text, request_start, 0.0))

    def _drain(self, primary: PipelineResult) -> PipelineResult:
        """Invoke queued goals FIFO after ``primary``; side effects applied here.

        The pure transition already removed each goal before we run it, so a
        goal that fails planning (and therefore never starts an execution)
        cannot wedge the queue: the loop keeps taking the next pending item.
        A new barge-in enqueue during a drained goal is picked up by the same
        loop.
        """
        if self._deferred_queue is None:
            return primary

        follow_ups: list[PipelineResult] = []
        while True:
            outcome = self._deferred_queue.take_pending()
            match outcome:
                case Dequeued(item=item):
                    follow_ups.append(
                        self._run_transcript(item.goal, time.perf_counter(), 0.0)
                    )
                case NothingQueued():
                    break
                case _ as unreachable:
                    assert_never(unreachable)

        if not follow_ups:
            return primary
        return replace(primary, drained=tuple(follow_ups))

    def _run_transcript(
        self, transcript: str, request_start: float, stt_ms: float
    ) -> PipelineResult:
        """The plan/execute/report body shared by voice, text, and drains."""
        outcome = self._run_turn(transcript, request_start)
        results = list(outcome.results)
        planning_ms = outcome.planning_ms
        first_action_ms = outcome.first_action_ms
        interrupt = outcome.interrupt
        steers = 0

        # A steer stops the old sequence and replans from the new transcript.
        # Each pass re-arms the barge-in lifecycle, so a second steer during
        # the replan is handled the same way (bounded to avoid livelock).
        while outcome.aborted and isinstance(outcome.interrupt, Steer):
            if steers >= MAX_STEER_REPLANS:
                break
            steers += 1
            next_outcome = self._run_turn(outcome.interrupt.transcript, request_start)
            results.extend(next_outcome.results)
            planning_ms += next_outcome.planning_ms
            if first_action_ms is None:
                first_action_ms = next_outcome.first_action_ms
            if next_outcome.interrupt is not None:
                interrupt = next_outcome.interrupt
            outcome = next_outcome

        total_ms = (time.perf_counter() - request_start) * 1000.0

        # No dispatch (empty sequence) = no first-action measurement; report
        # it as missing rather than fabricating a duration.
        if first_action_ms is not None:
            self._emit_latency("first_action", first_action_ms)
        self._emit_latency("total", total_ms, succeeded=outcome.succeeded)

        error = outcome.error
        if (
            outcome.aborted
            and isinstance(outcome.interrupt, Steer)
            and steers >= MAX_STEER_REPLANS
        ):
            error = f"steer limit ({MAX_STEER_REPLANS}) reached; sequence stopped"

        return PipelineResult(
            transcript=transcript,
            sequence=outcome.sequence,
            results=results,
            succeeded=outcome.succeeded,
            latency=LatencyBreakdown(
                stt_ms=stt_ms,
                planning_ms=planning_ms,
                first_action_ms=first_action_ms,
                total_ms=total_ms,
            ),
            error=error,
            interrupt=interrupt,
        )

    # -- turn execution ----------------------------------------------------

    def _run_turn(self, transcript: str, request_start: float) -> _TurnOutcome:
        """Plan and execute one transcript; emit its planning latency and HUD."""
        self._emit(HudEvent(state=HudState.LISTENING, transcript=transcript))
        self._record_transcript(transcript)

        # 2. Tier-1 planning ----------------------------------------------
        plan_start = time.perf_counter()
        try:
            sequence = self._planner.plan(transcript, self._pc_profile)
        except Exception as exc:
            planning_ms = (time.perf_counter() - plan_start) * 1000.0
            self._emit_latency("tier1_planning", planning_ms, error=type(exc).__name__)
            # No escalation in ticket 1: report and stop.
            self._emit(HudEvent(state=HudState.STOPPED, detail=str(exc)))
            self._record_verdict(False, str(exc))
            return _TurnOutcome(
                sequence=ActionSequence(steps=[]),
                results=[],
                succeeded=False,
                error=str(exc),
                planning_ms=planning_ms,
                first_action_ms=None,
                interrupt=None,
                aborted=False,
            )
        planning_ms = (time.perf_counter() - plan_start) * 1000.0
        self._emit_latency("tier1_planning", planning_ms)
        self._record_plan(sequence)

        # Tier 2 is deferred: an explicitly low-confidence guess stops here
        # instead of being dispatched to the OS (ADR-0001 escalation rule,
        # with the hard stop standing in for the missing escalation engine).
        if sequence.confidence < self._min_confidence:
            detail = (
                f"confidence {sequence.confidence:.2f} below threshold "
                f"{self._min_confidence:.2f} — not dispatching"
            )
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            return _TurnOutcome(
                sequence=sequence,
                results=[],
                succeeded=False,
                error=detail,
                planning_ms=planning_ms,
                first_action_ms=None,
                interrupt=None,
                aborted=False,
            )

        # 3. Execution -----------------------------------------------------
        # Warm the CDP/AX path for any app this sequence is about to touch.
        # Scheduling only: the service runs the warm on its own thread, so a
        # dead Chrome cannot delay or fail the action path (ticket 16).
        if self._warm is not None:
            self._warm.observe_sequence(sequence)

        report, first_action_ms, interrupted = self._execute_sequence(
            sequence, request_start
        )

        # A terminal barge-in decision accepted between the executor's final
        # post-step latch check and `execution_completed()` latches the abort
        # token *after* the report was built, so `report.aborted` is False —
        # but the user did stop this turn. The controller's terminal state
        # (what `execution_completed()` returned) is authoritative, so a
        # steer replans and an abort reports STOPPED instead of success.
        if not report.aborted and interrupted is not None:
            detail = _abort_detail(interrupted)
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            return _TurnOutcome(
                sequence=sequence,
                results=report.results,
                succeeded=False,
                error=detail,
                planning_ms=planning_ms,
                first_action_ms=first_action_ms,
                interrupt=interrupted,
                aborted=True,
            )

        if report.aborted:
            detail = _abort_detail(interrupted)
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            return _TurnOutcome(
                sequence=sequence,
                results=report.results,
                succeeded=False,
                error=detail,
                planning_ms=planning_ms,
                first_action_ms=first_action_ms,
                interrupt=interrupted,
                aborted=True,
            )

        if report.succeeded:
            self._emit(HudEvent(state=HudState.DONE))
            self._record_verdict(True)
            error = None
        else:
            if report.results:
                last = report.results[-1]
                # stderr can be empty on some failures; never emit a blank
                # detail — name the tool and exit code instead.
                detail = last.stderr or (
                    f"{last.step.tool} failed (exit {last.exit_code})"
                )
            else:
                detail = "no steps ran"
            self._emit(HudEvent(state=HudState.STOPPED, detail=detail))
            self._record_verdict(False, detail)
            error = detail

        return _TurnOutcome(
            sequence=sequence,
            results=report.results,
            succeeded=report.succeeded,
            error=error,
            planning_ms=planning_ms,
            first_action_ms=first_action_ms,
            interrupt=interrupted,
            aborted=False,
        )

    def _execute_sequence(
        self, sequence: ActionSequence, request_start: float
    ) -> tuple[ExecutionReport, float | None, StoppingDecision | None]:
        """Execute one sequence, bracketed by the barge-in and queue lifecycles."""
        # `first_action` measures from request start to first dispatch, so it
        # captures the whole pre-action budget (STT + planning + overhead).
        first_action_box: list[float] = []
        total_steps = len(sequence.steps)

        def _on_first_dispatch(dispatch_ts: float) -> None:
            first_action_box.append(dispatch_ts)

        def _on_step(index: int, _step, _ts: float) -> None:
            # index is 0-based; HUD wants 1-based progress.
            self._emit(
                HudEvent(
                    state=HudState.EXECUTING,
                    step_index=index + 1,
                    step_total=total_steps,
                )
            )

        barge_in_started = self._barge_in is not None
        queue_started = self._deferred_queue is not None

        # The Deferred Queue's Executing mode spans exactly the ActionSequence,
        # so barge-in Enqueues land while it is armed and drain after it ends.
        if self._deferred_queue is not None:
            self._deferred_queue.sequence_started()
        if self._barge_in is not None:
            self._barge_in.execution_started()

        try:
            try:
                with self._executor.hooks(
                    on_first_dispatch=_on_first_dispatch, on_step=_on_step
                ):
                    report = self._executor.run_with_report(sequence)
            finally:
                # Never leave the interrupt FSM armed after a run, even if a
                # controller ever raises.
                interrupted = (
                    self._barge_in.execution_completed()
                    if self._barge_in is not None
                    else None
                )
        finally:
            if self._deferred_queue is not None:
                self._deferred_queue.sequence_finished()

        # Every completed step becomes an addressable action record. The turn
        # verdict is recorded by `_run_turn`, which alone knows whether this
        # pass was interrupted, failed, or succeeded.
        for index, result in enumerate(report.results):
            self._record_action(index, total_steps, result)

        first_action_ms = (
            (first_action_box[0] - request_start) * 1000.0
            if first_action_box
            else None
        )
        return report, first_action_ms, interrupted

    # -- internals ---------------------------------------------------------

    def _record_transcript(self, text: str) -> None:
        if self._chat is not None:
            self._chat.transcript(text)

    def _record_plan(self, sequence: ActionSequence) -> None:
        if self._chat is not None:
            self._chat.plan(sequence)

    def _record_action(self, index: int, total: int, result: StepResult) -> None:
        if self._chat is not None:
            self._chat.action(index, total, result)

    def _record_verdict(self, succeeded: bool, detail: str | None = None) -> None:
        if self._chat is not None:
            self._chat.verdict(succeeded, detail)

    def _emit_latency(self, stage: str, ms: float, **fields) -> None:
        emit_latency(stage, ms, sink=self._log, **fields)


def _abort_detail(interrupted: StoppingDecision | None) -> str:
    match interrupted:
        case Abort():
            return "aborted by user"
        case Steer() as steer:
            return f"steering: {steer.transcript}"
        case None:
            return "interrupted"
        case _ as unreachable:
            assert_never(unreachable)
