"""Barge-in: speech during execution -> classifier -> interrupt decision.

Ticket 10. While the Executor is running, captured speech is transcribed and
sent to the ticket-03 classifier seam (no new transport here). The label
becomes an :class:`InterruptDecision` tagged union, and a pure FSM decides what
that decision does to the in-flight sequence:

* :class:`Abort`   — kill the current step and stop the sequence. State is left
  as-is; there is no undo.
* :class:`Steer`   — the same kill, plus the caller replans from the new
  transcript. The Pipeline performs that replan after the executor has stopped.
* :class:`Enqueue` — no effect on the current sequence; the goal is handed to
  the ticket-11 Deferred Queue seam (not built here).
* :class:`Ignore`  — nothing.

Classifier failure is **no evidence, never an abort**. A dead transport, a
degraded verdict, a non-label answer, or a malformed transcript all become
``Ignore(reason=..., degraded=True)`` and the sequence keeps running. Nothing
is fabricated.

Latency: the ticket target is <100ms per interrupt decision (~30ms classifier
forward pass). Those are **design targets, not measurements** — the real
classifier p50/p99 is unverified until a TypeSafe key is run through the
ticket-03 probe. When the detailed classifier seam provides a measured
``latency_ms`` this module records it; the frozen contract-only path reports
``None`` rather than inventing a number.

Threading: the audio/STT side calls :meth:`BargeInController.observe` while the
pipeline thread is inside ``Executor.run_with_report``. The FSM state is
serialized by a lock; an observation that was classified against an execution
that has since ended or been replaced is dropped instead of aborting the wrong
sequence. The effect is applied in the *same* lock hold that accepted the
decision: a decision is never dropped after its effect already landed, and a
stale effect can never re-arm a fresh execution's ``AbortToken``.

Re-entry (ticket 18, enforced): the effect callbacks (`AbortToken` kill,
`DeferredQueue.enqueue`) are plain data seams that must never call back into
this controller. A callback that does re-enter is a broken internal invariant
(B5), not bad data: it is detected by a thread-local guard and raises
``AssertionError`` instead of deadlocking on the non-reentrant controller lock.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, ClassVar, Protocol, assert_never, cast, final

from thera.classifier.jev_client import InterruptVerdict
from thera.contracts import InterruptLabel
from thera.execution.abort import AbortToken
from thera.latency import LogRecord, emit_latency

Log = Callable[[LogRecord], None]


# --------------------------------------------------------------------------
# Decisions: one frozen base + one variant per classifier label (B3)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class InterruptDecision:
    """What one barge-in utterance does to the running sequence.

    ``reason`` carries an honest explanation for a non-effect (idle, blank,
    degraded); ``degraded`` is True only when the classifier/parse layer could
    not produce a trustworthy label. Concrete variants fix :attr:`label`.
    """

    transcript: str
    latency_ms: float | None = None
    reason: str | None = None
    degraded: bool = False

    label: ClassVar[InterruptLabel]


@dataclass(frozen=True)
@final
class Abort(InterruptDecision):
    """Cancel the in-flight sequence immediately. No undo."""

    label: ClassVar[InterruptLabel] = InterruptLabel.ABORT


@dataclass(frozen=True)
@final
class Steer(InterruptDecision):
    """Abort the current step, then replan from the new transcript."""

    label: ClassVar[InterruptLabel] = InterruptLabel.STEER


@dataclass(frozen=True)
@final
class Enqueue(InterruptDecision):
    """Queue the utterance for after the current sequence (ticket 11 seam)."""

    label: ClassVar[InterruptLabel] = InterruptLabel.ENQUEUE


@dataclass(frozen=True)
@final
class Ignore(InterruptDecision):
    """Do nothing. Also the safe result of any degraded classification."""

    label: ClassVar[InterruptLabel] = InterruptLabel.IGNORE


#: The closed variant set of :class:`InterruptDecision` (B3). Exhaustive
#: matches dispatch on this alias, not the base class: mypy can only subtract
#: final variants from a union. The closedness is test-pinned by
#: test_exhaustiveness (exactly these four subclasses, nothing else).
InterruptDecisionUnion = Abort | Steer | Enqueue | Ignore

#: The decisions that can actually stop a sequence: only Abort/Steer enter the
#: Interrupted state (Enqueue/Ignore leave the sequence running), so the
#: Pipeline's interrupt fields and `_abort_detail` dispatch on this narrower
#: alias (B3: the type says what the FSM already guarantees).
StoppingDecision = Abort | Steer


def decision_from_label(
    label: InterruptLabel,
    transcript: str,
    *,
    latency_ms: float | None = None,
    reason: str | None = None,
    degraded: bool = False,
) -> InterruptDecisionUnion:
    """Turn a classifier label into its decision variant.

    A degraded result is always :class:`Ignore`, even if the label names
    ``abort``: a classifier that could not answer must never stop the user's
    work by accident.
    """
    if degraded or label is InterruptLabel.IGNORE:
        return Ignore(transcript, latency_ms, reason, degraded)

    match label:
        case InterruptLabel.ABORT:
            return Abort(transcript, latency_ms, reason, degraded)
        case InterruptLabel.STEER:
            return Steer(transcript, latency_ms, reason, degraded)
        case InterruptLabel.ENQUEUE:
            return Enqueue(transcript, latency_ms, reason, degraded)
        case _ as unreachable:
            assert_never(unreachable)


# --------------------------------------------------------------------------
# Effects: what the caller must apply after the pure transition
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class NoEffect:
    """The decision changes nothing."""


@dataclass(frozen=True)
class KillStep:
    """Kill the current step and stop the sequence."""


@dataclass(frozen=True)
class Replan:
    """Kill the current step, then plan again from ``transcript``."""

    transcript: str


@dataclass(frozen=True)
class DeferGoal:
    """Hand ``transcript`` to the Deferred Queue (ticket 11)."""

    transcript: str


InterruptEffect = NoEffect | KillStep | Replan | DeferGoal


# --------------------------------------------------------------------------
# The interrupt lifecycle: one pure reduce(state, event, now) (B6)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Idle:
    """No sequence is executing, so barge-in is not an interrupt."""


@dataclass(frozen=True)
class Running:
    """A sequence is executing and speech may interrupt it."""

    started_at: float


@dataclass(frozen=True)
class Interrupted:
    """The running sequence was stopped by an abort/steer; terminal until done."""

    decision: StoppingDecision
    at: float


InterruptState = Idle | Running | Interrupted


@dataclass(frozen=True)
class ExecutionStarted:
    """The executor has begun a sequence."""


@dataclass(frozen=True)
class ExecutionCompleted:
    """The executor returned (normally, by failure, or by abort)."""


@dataclass(frozen=True)
class BargeIn:
    """A classified barge-in utterance."""

    decision: InterruptDecisionUnion


InterruptEvent = ExecutionStarted | ExecutionCompleted | BargeIn


@dataclass(frozen=True)
class InterruptTransition:
    """The next state and the side effect the caller applies after the reduce."""

    state: InterruptState
    effect: InterruptEffect


def reduce(
    state: InterruptState, event: InterruptEvent, now: float
) -> InterruptTransition:
    """Pure lifecycle transition. No side effects, no clock reads.

    Impossible combinations raise ``AssertionError``: they are internal
    invariant violations (the pipeline owns this lifecycle), not bad data (B5).
    """
    match state:
        case Idle():
            match event:
                case ExecutionStarted():
                    return InterruptTransition(Running(started_at=now), NoEffect())
                case ExecutionCompleted():
                    raise AssertionError("execution completed while no execution was running")
                case BargeIn():
                    return InterruptTransition(state, NoEffect())
                case _ as unreachable:
                    assert_never(unreachable)

        case Running():
            match event:
                case ExecutionStarted():
                    raise AssertionError("execution started while one was already running")
                case ExecutionCompleted():
                    return InterruptTransition(Idle(), NoEffect())
                case BargeIn(decision):
                    return _barge_in_transition(state, decision, now)
                case _ as unreachable:
                    assert_never(unreachable)

        case Interrupted():
            match event:
                case ExecutionStarted():
                    raise AssertionError(
                        "execution started from an interrupted state; the previous "
                        "execution must complete first"
                    )
                case ExecutionCompleted():
                    return InterruptTransition(Idle(), NoEffect())
                case BargeIn():
                    # The sequence is already stopping. A second utterance must not
                    # kill twice or overwrite the decision that is being applied.
                    return InterruptTransition(state, NoEffect())
                case _ as unreachable:
                    assert_never(unreachable)

        case _ as unreachable:
            assert_never(unreachable)


def _barge_in_transition(
    running: Running, decision: InterruptDecisionUnion, now: float
) -> InterruptTransition:
    match decision:
        case Abort():
            return InterruptTransition(Interrupted(decision, now), KillStep())
        case Steer():
            return InterruptTransition(
                Interrupted(decision, now), Replan(decision.transcript)
            )
        case Enqueue():
            return InterruptTransition(running, DeferGoal(decision.transcript))
        case Ignore():
            return InterruptTransition(running, NoEffect())
        case _ as unreachable:
            assert_never(unreachable)


# --------------------------------------------------------------------------
# Classifier seam + controller
# --------------------------------------------------------------------------


class InterruptClassifier(Protocol):
    """The classifier slice barge-in needs (the frozen contract's method)."""

    def classify_interrupt(self, transcript: str) -> InterruptLabel: ...


class _EffectReentryGuard:
    """Detects an effect callback calling back into the controller.

    The delta-review lock invariant says every ``_apply`` callback (the abort
    kill, the queue hand-off) is a plain data seam. That is now *enforced*: the
    guard is a per-controller thread-local flag raised around the
    effect-application window only, and every public entry point refuses to run
    while it is set. Without it, a violating callback would deadlock forever on
    the non-reentrant controller lock raised during ``observe``'s second lock
    hold — silence, not a crash. Re-entry from ``_classify`` (e.g. a slow
    classifier that completes the execution it was classified against) stays
    outside the window and remains the tested stale-drop behaviour.
    """

    def __init__(self) -> None:
        self._active = threading.local()

    def check(self, surface: str) -> None:
        """Raise when the caller re-enters while an effect is being applied."""
        if getattr(self._active, "flag", False):
            raise AssertionError(
                f"BargeInController.{surface} re-entered while an interrupt "
                "effect was being applied: the kill/enqueue callbacks must be "
                "plain data seams that never call back into this controller"
            )

    def applying(self) -> "_ApplyingEffect":
        return _ApplyingEffect(self._active)


class _ApplyingEffect:
    """Context marking the current thread as inside effect application."""

    def __init__(self, local: "threading.local") -> None:
        self._local = local

    def __enter__(self) -> None:
        self._local.flag = True

    def __exit__(self, *_exc: object) -> None:
        self._local.flag = False


@dataclass(frozen=True)
class InterruptOutcome:
    """One observation: the decision, the effect, and whether it was applied."""

    decision: InterruptDecisionUnion
    effect: InterruptEffect
    killed_step: bool = False
    enqueued: bool = False
    detail: str | None = None


class BargeInController:
    """Classify barge-in speech and apply the resulting state transition.

    The ``abort_token`` is shared with the Executor (``Executor(controller,
    abort_token=barge_in.abort_token)``). ``enqueue`` is the ticket-11 Deferred
    Queue seam; when it is absent an ``Enqueue`` is reported as
    ``enqueued=False`` with a detail naming the missing seam rather than
    silently pretending the goal was queued.

    Constructor misuse raises ``ValueError``. Classifier and transcript
    failures degrade with a reason and never raise; a kill-path failure is
    contained by the latch (the sequence still stops at the next step
    boundary) and is reported as ``killed_step=False``.
    """

    def __init__(
        self,
        classifier: InterruptClassifier,
        *,
        abort_token: AbortToken,
        enqueue: Callable[[str], bool] | None = None,
        log: Log | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        if not callable(getattr(classifier, "classify_interrupt", None)):
            raise ValueError(
                "classifier must provide classify_interrupt(transcript), "
                f"got {type(classifier).__name__}"
            )
        if (
            not callable(getattr(abort_token, "request", None))
            or not callable(getattr(abort_token, "reset", None))
            or not isinstance(getattr(abort_token, "requested", None), bool)
        ):
            raise ValueError(
                "abort_token must be an AbortToken-shaped latch "
                f"(request() + reset() + requested), got "
                f"{type(abort_token).__name__}"
            )
        if enqueue is not None and not callable(enqueue):
            raise ValueError(
                f"enqueue must be callable or None, got {type(enqueue).__name__}"
            )
        if log is not None and not callable(log):
            raise ValueError(f"log must be callable or None, got {type(log).__name__}")
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")

        self._classifier = classifier
        self._abort_token = abort_token
        self._enqueue = enqueue
        self._log = log
        self._clock = clock
        self._lock = threading.Lock()
        self._reentry = _EffectReentryGuard()
        self._state: InterruptState = Idle()
        self._epoch = 0
        self._last_outcome: InterruptOutcome | None = None

    # -- state -------------------------------------------------------------

    @property
    def abort_token(self) -> AbortToken:
        """The latch the Executor must share with this controller."""
        return self._abort_token

    @property
    def state(self) -> InterruptState:
        with self._lock:
            return self._state

    @property
    def last_outcome(self) -> InterruptOutcome | None:
        """The most recent observation (including ignored/degraded ones)."""
        with self._lock:
            return self._last_outcome

    def reconfigure(self, classifier: InterruptClassifier) -> None:
        """Swap the classifier seam in place (ticket 27 apply-keys).

        NEXT-TURN semantics, deliberately the same as the pipeline's: an
        ``observe()`` that has already passed its entry checks keeps the
        classifier it resolved (the classification call itself reads
        ``self._classifier`` after the entry lock hold, so a swap can at worst
        race one in-flight observation across the old/new seam — never an
        effect or a decision already applied). A classifier installed after
        the current classification lands is what the next observation picks
        up. The FSM state, epoch and abort latch are untouched.
        """
        if not callable(getattr(classifier, "classify_interrupt", None)):
            raise ValueError(
                "classifier must provide classify_interrupt(transcript), "
                f"got {type(classifier).__name__}"
            )
        with self._lock:
            self._classifier = classifier

    def execution_started(self) -> None:
        """Begin a sequence: arm the FSM and clear any previous abort latch."""
        self._reentry.check("execution_started")
        now = self._clock()
        with self._lock:
            self._epoch += 1
            self._abort_token.reset()
            transition = reduce(self._state, ExecutionStarted(), now)
            self._state = transition.state
            self._last_outcome = None

    def execution_completed(self) -> StoppingDecision | None:
        """End the sequence; return the abort/steer that stopped it, if any."""
        self._reentry.check("execution_completed")
        now = self._clock()
        with self._lock:
            previous = self._state
            self._epoch += 1
            transition = reduce(previous, ExecutionCompleted(), now)
            self._state = transition.state

        match previous:
            case Interrupted(decision=decision):
                return decision
            case Idle() | Running():
                return None
            case _ as unreachable:
                assert_never(unreachable)

    # -- input -------------------------------------------------------------

    def observe(self, transcript: str) -> InterruptOutcome:
        """Classify one barge-in utterance and apply its effect.

        Called from the audio/STT side during execution. Returns an honest
        ``Ignore`` (never a raise, never a fabricated abort) when there is no
        execution, the transcript is unusable, or the classifier fails. A
        callback that re-enters this controller from an applied effect raises
        ``AssertionError`` (B5: logic violation, see module docstring).
        """
        self._reentry.check("observe")
        text = transcript.strip() if isinstance(transcript, str) else ""
        if not text:
            return self._record(
                InterruptOutcome(
                    decision=Ignore(
                        text,
                        reason=(
                            "empty barge-in transcript; not sent to the classifier"
                            if isinstance(transcript, str)
                            else f"barge-in transcript must be a string, got "
                            f"{type(transcript).__name__}"
                        ),
                        degraded=not isinstance(transcript, str),
                    ),
                    effect=NoEffect(),
                )
            )

        with self._lock:
            running = isinstance(self._state, Running)
            epoch = self._epoch
        if not running:
            return self._record(
                InterruptOutcome(
                    decision=Ignore(text, reason="no execution in flight"),
                    effect=NoEffect(),
                )
            )

        decision = self._classify(text)

        now = self._clock()
        effect: InterruptEffect = NoEffect()
        killed_step = False
        enqueued = False
        detail: str | None = None
        with self._lock:
            stale = epoch != self._epoch or not isinstance(self._state, Running)
            if not stale:
                transition = reduce(self._state, BargeIn(decision), now)
                self._state = transition.state
                effect = transition.effect
                # The effect is applied inside the same lock hold that
                # accepted the decision. The epoch check above guards only
                # the FSM transition; a lock-released effect application
                # would let an execution_completed() + execution_started()
                # pair interpose, and the then-stale kill would re-arm the
                # next execution's freshly reset token. Everything _apply
                # calls (the abort latch, the enqueue hand-off) is a plain
                # data seam that never calls back into this controller —
                # and that invariant is now *enforced*: the re-entry guard
                # below crashes a violating callback instead of deadlocking
                # on this non-reentrant lock (ticket 18).
                with self._reentry.applying():
                    killed_step, enqueued, detail = self._apply(effect)

        if stale:
            # A slow classifier must not stop a different execution.
            return self._record(
                InterruptOutcome(
                    decision=Ignore(text, reason="execution changed while classifying"),
                    effect=NoEffect(),
                )
            )

        return self._record(
            InterruptOutcome(
                decision=decision,
                effect=effect,
                killed_step=killed_step,
                enqueued=enqueued,
                detail=detail,
            )
        )

    # -- internals ---------------------------------------------------------

    def _classify(self, text: str) -> InterruptDecisionUnion:
        # Only the classifier call is wrapped: a future label variant must hit
        # its exhaustiveness assertion loudly, not be swallowed as bad data.
        attempted_detailed = False
        verdict: object = None
        label: object = None
        try:
            detailed = getattr(self._classifier, "classify_interrupt_detailed", None)
            if callable(detailed):
                attempted_detailed = True
                verdict = cast(Callable[[str], InterruptVerdict], detailed)(text)
            else:
                label = self._classifier.classify_interrupt(text)
        except Exception as exc:  # classifier failure is no evidence, never a raise
            decision: InterruptDecisionUnion = Ignore(
                text, reason=f"classifier failed: {exc}", degraded=True
            )
        else:
            decision = (
                self._decision_from_verdict(text, verdict)
                if attempted_detailed
                else self._decision_from_label(text, label)
            )
        self._record_latency(decision)
        return decision

    @staticmethod
    def _decision_from_label(
        text: str, label: object
    ) -> InterruptDecisionUnion:
        if not isinstance(label, InterruptLabel):
            return Ignore(
                text,
                reason=f"classifier returned a non-label answer {label!r}",
                degraded=True,
            )
        return decision_from_label(label, text)

    @staticmethod
    def _decision_from_verdict(
        text: str, verdict: object
    ) -> InterruptDecisionUnion:
        if not isinstance(verdict, InterruptVerdict):
            return Ignore(
                text,
                reason=(
                    "detailed classifier returned "
                    f"{type(verdict).__name__}, not an InterruptVerdict"
                ),
                degraded=True,
            )

        latency = (
            float(verdict.latency_ms)
            if _valid_latency(verdict.latency_ms)
            else None
        )
        if verdict.degraded_reason is not None:
            return Ignore(
                text, latency, verdict.degraded_reason, degraded=True
            )
        if not isinstance(verdict.label, InterruptLabel):
            return Ignore(
                text,
                latency,
                f"detailed classifier returned a non-label {verdict.label!r}",
                degraded=True,
            )
        return decision_from_label(verdict.label, text, latency_ms=latency)

    def _record_latency(self, decision: InterruptDecision) -> None:
        if decision.latency_ms is None:
            return
        emit_latency(
            "interrupt_classify",
            decision.latency_ms,
            sink=self._log,
            label=decision.label.value,
            degraded=decision.degraded,
        )

    def _apply(self, effect: InterruptEffect) -> tuple[bool, bool, str | None]:
        match effect:
            case NoEffect():
                return False, False, None
            case KillStep():
                return self._abort_token.request(), False, None
            case Replan():
                # Replanning belongs to the pipeline thread once the executor
                # has stopped; this side only aborts.
                return self._abort_token.request(), False, None
            case DeferGoal(transcript=goal):
                if self._enqueue is None:
                    return (
                        False,
                        False,
                        "deferred queue is not wired yet (ticket 11); goal not queued",
                    )
                try:
                    accepted = bool(self._enqueue(goal))
                except AssertionError:
                    # B5: an AssertionError escaping a callback is the
                    # re-entry guard, a logic violation — it must crash, not
                    # become a "queue rejected it" degradation.
                    raise
                except Exception as exc:  # queue failure is data, not a crash
                    return False, False, f"deferred queue rejected the goal: {exc}"
                # An idle queue refuses by design (its InvokeNow needs a
                # caller that can run the goal — the controller has no
                # invoke seam), so a refused goal is honestly not queued.
                return False, accepted, (
                    None if accepted
                    else "deferred queue did not accept the goal (not queued)"
                )
            case _ as unreachable:
                assert_never(unreachable)

    def _record(self, outcome: InterruptOutcome) -> InterruptOutcome:
        with self._lock:
            self._last_outcome = outcome
        return outcome


def _valid_latency(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value)) and float(value) >= 0.0


__all__ = [
    "Abort",
    "BargeIn",
    "BargeInController",
    "DeferGoal",
    "Enqueue",
    "ExecutionCompleted",
    "ExecutionStarted",
    "Idle",
    "Ignore",
    "InterruptClassifier",
    "InterruptDecision",
    "InterruptEffect",
    "InterruptEvent",
    "InterruptOutcome",
    "InterruptState",
    "InterruptTransition",
    "Interrupted",
    "KillStep",
    "NoEffect",
    "Replan",
    "Running",
    "Steer",
    "decision_from_label",
    "reduce",
]
