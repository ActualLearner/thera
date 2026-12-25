"""Barge-in: interrupted speech -> classifier -> abort / steer / enqueue / ignore.

Ticket 10. The seams under test are:

  * the ticket-03 classifier client (a fake returns canned labels/verdicts),
  * the pure interrupt FSM (`reduce(state, event, now)`),
  * the injected kill callback (`AbortToken(kill=...)`),
  * the executor's abort latch, and
  * the pipeline's abort/steer integration.

Everything is hermetic: no network, no microphone, no subprocess. The
"barge-in thread" in the pipeline tests is a synchronous callback invoked from
the fake controller while the executor is inside a step.
"""

from __future__ import annotations

import subprocess
import threading
from typing import Callable, cast

import pytest

from thera.classifier.jev_client import InterruptVerdict
from thera.contracts import (
    ActionSequence,
    HudEvent,
    HudState,
    InterruptLabel,
    Step,
    StepResult,
)
from thera.execution.abort import AbortToken
from thera.execution.executor import Executor
from thera.execution.linux import LinuxController, PopenRunner
from thera.execution.pipeline import Pipeline
from thera.interrupts.barge_in import (
    Abort,
    BargeIn,
    BargeInController,
    DeferGoal,
    Enqueue,
    ExecutionCompleted,
    ExecutionStarted,
    Idle,
    Ignore,
    InterruptClassifier,
    InterruptDecision,
    InterruptDecisionUnion,
    InterruptOutcome,
    Interrupted,
    KillStep,
    NoEffect,
    Replan,
    Running,
    Steer,
    decision_from_label,
    reduce,
)

# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeClassifier:
    """Canned labels; records transcripts. Exactly the frozen contract slice."""

    def __init__(self, *answers: object) -> None:
        self.answers = list(answers)
        self.calls: list[str] = []

    def classify_interrupt(self, transcript: str) -> object:
        self.calls.append(transcript)
        if not self.answers:
            return InterruptLabel.IGNORE
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class DetailedFakeClassifier(FakeClassifier):
    """Canned `InterruptVerdict`s through the ticket-03 detailed seam."""

    def __init__(self, *answers: object) -> None:
        super().__init__()
        self.verdicts = list(answers)

    def classify_interrupt_detailed(self, transcript: str) -> object:
        self.calls.append(transcript)
        if not self.verdicts:
            return InterruptVerdict(label=InterruptLabel.IGNORE)
        answer = self.verdicts.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class KillRecorder:
    def __init__(self, result: bool = True) -> None:
        self.calls = 0
        self._result = result

    def __call__(self) -> bool:
        self.calls += 1
        return self._result


def _as_classifier(
    fake: FakeClassifier | DetailedFakeClassifier | object,
) -> InterruptClassifier:
    """The fakes deliberately answer off-contract objects so the degradation
    paths get exercised; BargeInController re-validates at runtime, so this
    cast only records that the fake satisfies the seam it fakes."""
    return cast(InterruptClassifier, fake)


def _as_token(fake: object) -> AbortToken:
    """Same seam-shape cast as `_as_classifier`: the controller re-validates
    the request/reset/requested latch shape at runtime."""
    return cast(AbortToken, fake)


def _controller(
    *answers: object,
    kill_result: bool = True,
    enqueue: Callable[[str], bool] | None = None,
) -> tuple[BargeInController, FakeClassifier, KillRecorder, AbortToken]:
    classifier = FakeClassifier(*answers)
    kill = KillRecorder(kill_result)
    token = AbortToken(kill=kill)
    controller = BargeInController(
        _as_classifier(classifier), abort_token=token, enqueue=enqueue
    )
    return controller, classifier, kill, token


def _detailed_controller(
    *verdicts: object,
) -> tuple[BargeInController, DetailedFakeClassifier, KillRecorder, AbortToken]:
    classifier = DetailedFakeClassifier(*verdicts)
    kill = KillRecorder()
    token = AbortToken(kill=kill)
    return (
        BargeInController(_as_classifier(classifier), abort_token=token),
        classifier,
        kill,
        token,
    )


# --------------------------------------------------------------------------
# Decisions: tagged union + exhaustive label mapping (B3)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "variant"),
    [
        (InterruptLabel.ABORT, Abort),
        (InterruptLabel.STEER, Steer),
        (InterruptLabel.ENQUEUE, Enqueue),
        (InterruptLabel.IGNORE, Ignore),
    ],
)
def test_decision_from_label_maps_every_classifier_label(
    label: InterruptLabel, variant: type[InterruptDecision]
) -> None:
    decision = decision_from_label(label, "something")

    assert isinstance(decision, variant)
    assert decision.label is label
    assert decision.transcript == "something"


def test_degraded_label_mapping_never_fabricates_an_abort() -> None:
    decision = decision_from_label(
        InterruptLabel.ABORT,
        "stop",
        latency_ms=1.5,
        reason="classifier timed out",
        degraded=True,
    )

    assert isinstance(decision, Ignore)
    assert decision.label is InterruptLabel.IGNORE
    assert decision.degraded is True
    assert decision.reason == "classifier timed out"
    assert decision.latency_ms == 1.5


def test_an_unknown_decision_variant_fails_the_exhaustiveness_proof() -> None:
    """A new variant added without updating the reducer must fail a test."""

    class FutureVariant(InterruptDecision):  # a variant the reducer cannot know
        label = InterruptLabel.ABORT

    with pytest.raises(AssertionError):
        reduce(
        Running(0.0),
        BargeIn(cast(InterruptDecisionUnion, FutureVariant("stop"))),
        1.0,
    )


def test_an_unknown_label_fails_the_exhaustiveness_proof() -> None:
    """A new classifier label must fail loudly, not degrade into an ignore."""

    class FutureLabel:
        pass

    with pytest.raises(AssertionError):
        decision_from_label(cast(InterruptLabel, FutureLabel()), "stop")


# --------------------------------------------------------------------------
# Pure FSM: reduce(state, event, now)
# --------------------------------------------------------------------------


def test_execution_started_moves_idle_to_running_at_the_given_time() -> None:
    transition = reduce(Idle(), ExecutionStarted(), now=42.0)

    assert transition.state == Running(started_at=42.0)
    assert isinstance(transition.effect, NoEffect)


def test_abort_interrupts_a_running_sequence_and_requests_a_step_kill() -> None:
    decision = Abort("stop", latency_ms=9.0)

    transition = reduce(Running(1.0), BargeIn(decision), now=2.0)

    assert transition.state == Interrupted(decision=decision, at=2.0)
    assert isinstance(transition.effect, KillStep)


def test_steer_interrupts_and_requests_a_replan_from_the_new_transcript() -> None:
    decision = Steer("open firefox instead")

    transition = reduce(Running(1.0), BargeIn(decision), now=2.0)

    assert isinstance(transition.state, Interrupted)
    assert transition.effect == Replan("open firefox instead")


def test_enqueue_does_not_interrupt_the_running_sequence() -> None:
    decision = Enqueue("when you're done, open music")

    transition = reduce(Running(1.0), BargeIn(decision), now=2.0)

    assert transition.state == Running(started_at=1.0)
    assert transition.effect == DeferGoal("when you're done, open music")


def test_ignore_leaves_the_running_sequence_untouched() -> None:
    transition = reduce(Running(1.0), BargeIn(Ignore("nice weather")), now=2.0)

    assert transition.state == Running(started_at=1.0)
    assert isinstance(transition.effect, NoEffect)


def test_barge_in_while_idle_is_inert() -> None:
    transition = reduce(Idle(), BargeIn(Abort("stop")), now=2.0)

    assert transition.state == Idle()
    assert isinstance(transition.effect, NoEffect)


def test_a_second_barge_in_after_an_interrupt_is_terminal() -> None:
    interrupted = Interrupted(decision=Abort("stop"), at=2.0)

    transition = reduce(interrupted, BargeIn(Abort("stop again")), now=3.0)

    assert transition.state == interrupted
    assert isinstance(transition.effect, NoEffect)


def test_execution_completion_returns_to_idle_from_running() -> None:
    transition = reduce(Running(1.0), ExecutionCompleted(), now=3.0)

    assert transition.state == Idle()
    assert isinstance(transition.effect, NoEffect)


def test_execution_completion_returns_to_idle_from_interrupted() -> None:
    interrupted = Interrupted(decision=Steer("do x"), at=2.0)

    transition = reduce(interrupted, ExecutionCompleted(), now=3.0)

    assert transition.state == Idle()


def test_starting_while_already_running_is_an_internal_invariant_violation() -> None:
    with pytest.raises(AssertionError):
        reduce(Running(1.0), ExecutionStarted(), now=2.0)


def test_completing_while_idle_is_an_internal_invariant_violation() -> None:
    with pytest.raises(AssertionError):
        reduce(Idle(), ExecutionCompleted(), now=2.0)


def test_reduce_is_pure() -> None:
    state = Running(started_at=1.0)
    event = BargeIn(Abort("stop"))

    first = reduce(state, event, now=2.0)
    second = reduce(state, event, now=2.0)

    assert first == second
    assert state == Running(started_at=1.0)


# --------------------------------------------------------------------------
# Controller: classification + effect application
# --------------------------------------------------------------------------


def test_abort_label_requests_the_abort_latch_and_calls_the_kill_path() -> None:
    controller, classifier, kill, token = _controller(InterruptLabel.ABORT)
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Abort)
    assert kill.calls == 1
    assert outcome.killed_step is True
    assert token.requested is True
    assert classifier.calls == ["stop"]


def test_steer_label_aborts_and_surfaces_the_new_transcript_for_replanning() -> None:
    controller, _, kill, token = _controller(InterruptLabel.STEER)
    controller.execution_started()

    outcome = controller.observe("open firefox instead")

    assert isinstance(outcome.decision, Steer)
    assert outcome.effect == Replan("open firefox instead")
    assert kill.calls == 1
    assert token.requested is True


def test_ignore_label_does_not_touch_the_kill_path_or_the_latch() -> None:
    controller, _, kill, token = _controller(InterruptLabel.IGNORE)
    controller.execution_started()

    outcome = controller.observe("nice weather")

    assert isinstance(outcome.decision, Ignore)
    assert isinstance(outcome.effect, NoEffect)
    assert kill.calls == 0
    assert token.requested is False


def test_enqueue_label_delegates_to_the_injected_deferred_queue_seam() -> None:
    enqueued: list[str] = []

    def enqueue(goal: str) -> bool:
        enqueued.append(goal)
        return True

    controller, _, kill, token = _controller(
        InterruptLabel.ENQUEUE, enqueue=enqueue
    )
    controller.execution_started()

    outcome = controller.observe("when you're done, open music")

    assert isinstance(outcome.decision, Enqueue)
    assert outcome.effect == DeferGoal("when you're done, open music")
    assert enqueued == ["when you're done, open music"]
    assert outcome.enqueued is True
    assert kill.calls == 0
    assert token.requested is False


def test_enqueue_without_a_queue_hook_is_honestly_unapplied() -> None:
    """Ticket 11 owns the queue; this ticket must not pretend to enqueue."""

    controller, _, _, token = _controller(InterruptLabel.ENQUEUE)
    controller.execution_started()

    outcome = controller.observe("after that, open music")

    assert isinstance(outcome.decision, Enqueue)
    assert outcome.enqueued is False
    assert outcome.detail is not None
    assert "ticket 11" in outcome.detail
    assert token.requested is False


def test_an_enqueue_the_queue_refuses_is_reported_not_queued() -> None:
    """M-A: an idle-queue InvokeNow degrades the bool seam to False, so the
    barge-in outcome must say the goal was NOT queued — never a fabricated
    success while nothing will invoke it."""

    def refusing(goal: str) -> bool:
        return False

    controller, _, _, _ = _controller(InterruptLabel.ENQUEUE, enqueue=refusing)
    controller.execution_started()

    outcome = controller.observe("when you're done, open music")

    assert isinstance(outcome.decision, Enqueue)
    assert outcome.enqueued is False
    assert outcome.detail is not None
    assert "not queued" in outcome.detail


def test_a_dead_classifier_degrades_to_ignore_and_never_aborts() -> None:
    controller, classifier, kill, token = _controller(RuntimeError("transport down"))
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert outcome.decision.reason is not None
    assert "transport down" in outcome.decision.reason
    assert kill.calls == 0
    assert token.requested is False
    assert classifier.calls == ["stop"]


def test_a_non_label_answer_degrades_to_ignore() -> None:
    controller, _, kill, token = _controller("abort")  # a bare string, not the enum
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert kill.calls == 0
    assert token.requested is False


def test_a_degraded_detailed_verdict_stays_ignore_even_if_it_names_abort() -> None:
    controller, _, kill, token = _detailed_controller(
        InterruptVerdict(
            label=InterruptLabel.ABORT,
            latency_ms=3.0,
            degraded_reason="classifier returned HTTP 500",
        )
    )
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert outcome.decision.reason is not None
    assert "HTTP 500" in outcome.decision.reason
    assert kill.calls == 0
    assert token.requested is False


def test_a_non_verdict_from_the_detailed_seam_degrades_to_ignore() -> None:
    controller, _, kill, token = _detailed_controller(
        {"label": "abort", "confidence": 0.99}
    )
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert kill.calls == 0


def test_a_detailed_verdict_with_a_non_label_degrades_to_ignore() -> None:
    controller, _, kill, token = _detailed_controller(
        InterruptVerdict(label=cast(InterruptLabel, "abort"))
    )
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.degraded is True
    assert "non-label" in (outcome.decision.reason or "")
    assert kill.calls == 0
    assert token.requested is False


def test_detailed_verdict_latency_and_confidence_reach_the_decision() -> None:
    controller, _, _, _ = _detailed_controller(
        InterruptVerdict(
            label=InterruptLabel.ABORT,
            latency_ms=12.5,
            choice="abort",
            confidence=0.91,
        )
    )
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Abort)
    assert outcome.decision.latency_ms == 12.5


def test_contract_only_classifier_reports_no_latency_measurement() -> None:
    controller, _, _, _ = _controller(InterruptLabel.ABORT)
    controller.execution_started()

    outcome = controller.observe("stop")

    assert outcome.decision.latency_ms is None


def test_detailed_verdict_emits_the_measured_classifier_latency() -> None:
    classifier = DetailedFakeClassifier(
        InterruptVerdict(label=InterruptLabel.ABORT, latency_ms=12.5, choice="abort")
    )
    records: list[dict] = []
    controller = BargeInController(
        _as_classifier(classifier),
        abort_token=AbortToken(kill=KillRecorder()),
        log=records.append,
    )
    controller.execution_started()

    controller.observe("stop")

    assert records[-1]["stage"] == "interrupt_classify"
    assert records[-1]["ms"] == 12.5
    assert records[-1]["label"] == "abort"
    assert records[-1]["degraded"] is False


def test_contract_only_classifier_emits_no_fabricated_latency() -> None:
    records: list[dict] = []
    controller = BargeInController(
        _as_classifier(FakeClassifier(InterruptLabel.ABORT)),
        abort_token=AbortToken(kill=KillRecorder()),
        log=records.append,
    )
    controller.execution_started()

    controller.observe("stop")

    assert records == []


def test_blank_barge_in_transcript_is_not_sent_to_the_classifier() -> None:
    controller, classifier, kill, token = _controller(InterruptLabel.ABORT)
    controller.execution_started()

    outcome = controller.observe("   ")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.reason is not None
    assert classifier.calls == []
    assert kill.calls == 0
    assert token.requested is False


def test_barge_in_while_idle_does_not_call_the_classifier_or_kill() -> None:
    controller, classifier, kill, token = _controller(InterruptLabel.ABORT)

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.reason is not None
    assert classifier.calls == []
    assert kill.calls == 0
    assert token.requested is False


def test_a_completed_execution_clears_the_interrupt_and_starts_fresh() -> None:
    controller, _, kill, token = _controller(
        InterruptLabel.ABORT, InterruptLabel.ABORT
    )
    controller.execution_started()
    controller.observe("stop")

    interrupted = controller.execution_completed()

    assert isinstance(interrupted, Abort)
    assert token.requested is True
    controller.execution_started()
    outcome = controller.observe("stop")
    assert isinstance(outcome.decision, Abort)
    assert kill.calls == 2


def test_a_second_barge_in_during_the_same_execution_does_not_kill_twice() -> None:
    controller, classifier, kill, _ = _controller(
        InterruptLabel.ABORT, InterruptLabel.ABORT
    )
    controller.execution_started()
    controller.observe("stop")

    second = controller.observe("stop again")

    assert isinstance(second.decision, Ignore)
    assert kill.calls == 1
    assert classifier.calls == ["stop"]  # terminal state: no second classification


def test_a_stale_kill_effect_cannot_rearm_the_next_executions_token() -> None:
    """A kill effect applied after the FSM's lock hold must not leak forward.

    The epoch check once guarded only the *state transition*: between the
    transition and a lock-released effect, an ``execution_completed()`` +
    ``execution_started()`` pair could interpose — the fresh execution's token
    would be reset and then the stale effect would re-arm it, killing the live
    next execution. The controller now applies the effect in the same lock
    hold, so this pin has a closed window and a surviving next execution.
    """

    class GatedRaceToken:
        """``AbortToken``-shaped double whose latch waits for the race.

        It enters ``request()``, publishes that, and latches only once the
        test's executor-side work is finished. A real latch cannot block; the
        gate exists so the executor side can be placed *before* the stale
        latch deterministically, without any sleeps.
        """

        def __init__(self) -> None:
            self.requested = False
            self.entered_request = threading.Event()
            self.executor_side_done = threading.Event()

        def reset(self) -> None:
            self.requested = False

        def request(self) -> bool:
            self.entered_request.set()
            assert self.executor_side_done.wait(5.0), "race never completed"
            self.requested = True
            return True

    def _controller_window_open(bci: BargeInController) -> bool:
        # Test-only probe of the exact question this fix answers: can the
        # executor side interpose between observing the FSM transition and
        # the kill effect landing? Reads the controller's private lock
        # because that lock *is* the window.
        lock = bci._lock  # noqa: SLF001 - the race window probe
        open_now = lock.acquire(blocking=False)
        if open_now:
            lock.release()
        return open_now

    token = GatedRaceToken()
    controller = BargeInController(
        _as_classifier(FakeClassifier(InterruptLabel.ABORT)),
        abort_token=_as_token(token),
    )
    controller.execution_started()

    outcome_box: list[InterruptOutcome] = []

    def observe_side() -> None:
        outcome_box.append(controller.observe("stop"))

    observer = threading.Thread(target=observe_side)
    observer.start()
    assert token.entered_request.wait(5.0)

    race_results: list[InterruptOutcome] = []
    started_next = threading.Event()

    if _controller_window_open(controller):
        # Buggy serialization: the window between the FSM transition and the
        # kill effect is open, so the executor side completes the old
        # execution and starts the next one *before* the stale latch. The
        # stale latch then arms the *next* execution's fresh token and the
        # assertion below goes red.
        def executor_side() -> None:
            controller.execution_completed()
            started_next.set()

        race = threading.Thread(target=executor_side)
        race.start()
        race.join(5.0)
        token.executor_side_done.set()
        observer.join(5.0)
        assert not observer.is_alive()
        assert started_next.is_set()
        assert token.requested is False, (
            "the stale kill effect re-armed the next execution's AbortToken"
        )
        return
    token.executor_side_done.set()
    observer.join(5.0)

    outcome = outcome_box[0]
    assert isinstance(outcome.decision, Abort)
    assert outcome.decision.transcript == "stop"
    # Serialized controller: the effect belongs to the (still-live) first
    # execution, so completion must report *its* decision, and the fresh
    # execution the test starts afterwards survives with a clean latch.
    interrupted = controller.execution_completed()
    assert isinstance(interrupted, Abort)
    controller.execution_started()
    assert token.requested is False


def test_a_result_that_arrives_after_the_execution_changed_is_dropped() -> None:
    """A slow classifier must not abort a *different* execution."""

    holder: dict[str, BargeInController] = {}

    class RacingClassifier:
        def classify_interrupt(self, transcript: str) -> InterruptLabel:
            holder["controller"].execution_completed()
            return InterruptLabel.ABORT

    kill = KillRecorder()
    token = AbortToken(kill=kill)
    controller = BargeInController(RacingClassifier(), abort_token=token)
    holder["controller"] = controller
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert outcome.decision.reason is not None
    assert kill.calls == 0
    assert token.requested is False


# --------------------------------------------------------------------------
# Ticket 18: the effect-application lock hold reaches the injected kill/enqueue
# seams, and a callback that re-enters the controller crashes (B5) instead of
# deadlocking on the non-reentrant lock or silently degrading to a False.
# --------------------------------------------------------------------------


def test_a_kill_callback_that_reenters_the_controller_crashes_not_degrades() -> None:
    box: dict[str, BargeInController] = {}

    def reentering_kill() -> bool:
        box["controller"].observe("stop again")
        return True

    token = AbortToken(kill=reentering_kill)
    controller = BargeInController(
        _as_classifier(FakeClassifier(InterruptLabel.ABORT)), abort_token=token
    )
    box["controller"] = controller
    controller.execution_started()

    with pytest.raises(AssertionError):
        controller.observe("stop")

    # The latch itself is already set: the invariant violation happens inside
    # the effect that set it. The crash is the point (B5), not recovery.
    assert token.requested is True


def test_an_enqueue_callback_that_reenters_the_controller_crashes_not_degrades() -> None:
    box: dict[str, BargeInController] = {}

    def reentering_enqueue(goal: str) -> bool:
        box["controller"].observe(goal)
        return True

    controller = BargeInController(
        _as_classifier(FakeClassifier(InterruptLabel.ENQUEUE)),
        abort_token=AbortToken(),
        enqueue=reentering_enqueue,
    )
    box["controller"] = controller
    controller.execution_started()

    with pytest.raises(AssertionError):
        controller.observe("when you're done, open gmail")


def test_an_effect_callback_that_completes_the_execution_also_crashes() -> None:
    box: dict[str, BargeInController] = {}

    def reentering_kill() -> bool:
        box["controller"].execution_completed()
        return True

    controller = BargeInController(
        _as_classifier(FakeClassifier(InterruptLabel.ABORT)),
        abort_token=AbortToken(kill=reentering_kill),
    )
    box["controller"] = controller
    controller.execution_started()

    with pytest.raises(AssertionError):
        controller.observe("stop")


def test_classifier_reentry_during_classification_is_not_a_guard_violation() -> None:
    """Re-entry from `_classify` (outside the effect window) is legal and keeps
    the stale-drop semantics — the guard trips only effect-callback re-entry."""

    holder: dict[str, BargeInController] = {}

    class CompletingClassifier:
        def classify_interrupt(self, transcript: str) -> InterruptLabel:
            holder["controller"].execution_completed()
            return InterruptLabel.ABORT

    kill = KillRecorder()
    token = AbortToken(kill=kill)
    controller = BargeInController(CompletingClassifier(), abort_token=token)
    holder["controller"] = controller
    controller.execution_started()

    outcome = controller.observe("stop")

    assert isinstance(outcome.decision, Ignore)
    assert kill.calls == 0
    assert token.requested is False


def test_controller_requires_a_classifier_with_classify_interrupt() -> None:
    with pytest.raises(ValueError):
        BargeInController(object(), abort_token=AbortToken())  # type: ignore[arg-type]


def test_controller_requires_a_usable_abort_token() -> None:
    with pytest.raises(ValueError):
        BargeInController(
            _as_classifier(FakeClassifier(InterruptLabel.IGNORE)),
            abort_token=object(),  # type: ignore[arg-type]
        )


def test_controller_requires_a_callable_enqueue_hook() -> None:
    with pytest.raises(ValueError):
        BargeInController(
            _as_classifier(FakeClassifier(InterruptLabel.IGNORE)),
            abort_token=AbortToken(),
            enqueue="not callable",  # type: ignore[arg-type]
        )


def test_controller_requires_a_callable_clock() -> None:
    with pytest.raises(ValueError):
        BargeInController(
            _as_classifier(FakeClassifier(InterruptLabel.IGNORE)),
            abort_token=AbortToken(),
            clock="not callable",  # type: ignore[arg-type]
        )


# --------------------------------------------------------------------------
# Abort latch + executor kill path
# --------------------------------------------------------------------------


class AbortingController:
    """Fake OSController that trips the abort latch during a chosen step."""

    def __init__(self, token: AbortToken, abort_on_step: int = 0) -> None:
        self._token = token
        self._abort_on_step = abort_on_step
        self.seen: list[Step] = []

    def execute(self, step: Step) -> StepResult:
        index = len(self.seen)
        self.seen.append(step)
        if index == self._abort_on_step:
            self._token.request()
        return StepResult(step=step, exit_code=0)


def test_abort_token_is_one_shot() -> None:
    kill = KillRecorder()
    token = AbortToken(kill=kill)

    assert token.request() is True
    assert token.request() is False
    assert kill.calls == 1
    assert token.requested is True

    token.reset()
    assert token.requested is False
    assert token.request() is True
    assert kill.calls == 2


def test_abort_token_without_a_kill_path_still_latches() -> None:
    token = AbortToken()

    assert token.request() is False
    assert token.requested is True


def test_abort_token_kill_failure_still_latches() -> None:
    def kill() -> bool:
        raise OSError("process group gone")

    token = AbortToken(kill=kill)

    assert token.request() is False
    assert token.requested is True


def test_executor_stops_after_the_step_that_requested_the_abort() -> None:
    token = AbortToken(kill=KillRecorder())
    first = Step("xdg-open", {"target": "https://a"})
    never = Step("bash", {"command": "echo unreachable"})
    controller = AbortingController(token)
    executor = Executor(controller, abort_token=token)

    report = executor.run_with_report(ActionSequence(steps=[first, never]))

    assert controller.seen == [first]
    assert report.aborted is True
    assert report.succeeded is False
    assert report.failed_step is None
    assert [result.step for result in report.results] == [first]


def test_executor_does_not_run_a_step_after_a_completed_abort_latch() -> None:
    token = AbortToken(kill=KillRecorder())
    first = Step("bash", {"command": "true"})
    second = Step("bash", {"command": "echo unreachable"})

    class BetweenStepsController:
        def __init__(self) -> None:
            self.seen: list[Step] = []

        def execute(self, step: Step) -> StepResult:
            self.seen.append(step)
            if len(self.seen) == 1:
                token.request()
            return StepResult(step=step, exit_code=0)

    controller = BetweenStepsController()
    report = Executor(controller, abort_token=token).run_with_report(
        ActionSequence(steps=[first, second])
    )

    assert controller.seen == [first]
    assert report.aborted is True
    assert len(report.results) == 1


def test_executor_never_escalates_an_aborted_step() -> None:
    """Abort is user intent, not a Tier-2 failure."""

    token = AbortToken(kill=KillRecorder())
    failing = Step("xdg-open", {"target": "https://nope"})
    escalations: list[Step] = []

    class KilledController:
        def execute(self, step: Step) -> StepResult:
            token.request()
            return StepResult(step=step, exit_code=-9, stderr="killed")

    report = Executor(
        KilledController(),
        on_escalation=lambda i, s, r: escalations.append(s),
        abort_token=token,
    ).run_with_report(ActionSequence(steps=[failing]))

    assert report.aborted is True
    assert report.succeeded is False
    assert report.failed_step is None
    assert escalations == []
    assert report.results[0].exit_code == -9


def test_a_run_without_an_abort_token_has_no_aborted_flag() -> None:
    class Controller:
        def execute(self, step: Step) -> StepResult:
            return StepResult(step=step, exit_code=0)

    report = Executor(Controller()).run_with_report(
        ActionSequence(steps=[Step("bash", {"command": "true"})])
    )

    assert report.aborted is False
    assert report.succeeded is True


# --------------------------------------------------------------------------
# LinuxController kill seam + PopenRunner
# --------------------------------------------------------------------------


class Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class KillableRunner:
    def __init__(self) -> None:
        self.kill_calls = 0
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout, env=None):  # noqa: ANN001 - test double
        self.calls.append(argv)
        return Completed()

    def kill(self) -> bool:
        self.kill_calls += 1
        return True


def test_linux_controller_delegates_kill_to_a_killable_runner() -> None:
    runner = KillableRunner()
    controller = LinuxController(runner=runner)

    assert controller.kill_current_step() is True
    assert runner.kill_calls == 1


def test_abort_token_can_wire_the_linux_kill_path() -> None:
    runner = KillableRunner()
    controller = LinuxController(runner=runner)
    token = AbortToken(kill=controller.kill_current_step)

    assert token.request() is True
    assert runner.kill_calls == 1
    assert token.requested is True


def test_linux_controller_reports_no_kill_when_the_runner_cannot_kill() -> None:
    class PlainRunner:
        def __call__(self, argv, timeout, env=None):  # noqa: ANN001 - test double
            return Completed()

    controller = LinuxController(runner=PlainRunner())

    assert controller.kill_current_step() is False


def test_kill_current_step_degrades_if_the_runner_kill_raises() -> None:
    class BrokenKillRunner(KillableRunner):
        def kill(self) -> bool:
            raise OSError("process group gone")

    controller = LinuxController(runner=BrokenKillRunner())

    assert controller.kill_current_step() is False


class FakeProcess:
    """Minimal Popen-shaped process whose communicate() blocks until killed."""

    def __init__(self) -> None:
        self.returncode = -9
        self.killed = False
        self.started = threading.Event()
        self._released = threading.Event()

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        self.started.set()
        assert self._released.wait(5.0), "fake process was never released"
        return "out", "err"

    def kill(self) -> None:
        self.killed = True
        self._released.set()

    def poll(self) -> int | None:
        return self.returncode if self.killed else None


def test_popen_runner_kills_an_in_flight_process() -> None:
    process = FakeProcess()
    runner = PopenRunner(spawn=lambda argv, **kwargs: process)
    result: list = []  # `_Completed` results from PopenRunner.__call__

    worker = threading.Thread(
        target=lambda: result.append(runner(["sleep", "99"], 30.0))
    )
    worker.start()
    assert process.started.wait(5.0)

    assert runner.kill() is True
    worker.join(5.0)

    assert not worker.is_alive()
    assert process.killed is True
    assert result and result[0].returncode == -9
    assert runner.kill() is False


def test_popen_runner_kill_without_a_live_process_reports_false() -> None:
    runner = PopenRunner(spawn=lambda argv, **kwargs: FakeProcess())

    assert runner.kill() is False


# --------------------------------------------------------------------------
# Pipeline integration: abort / steer / enqueue / ignore during execution
# --------------------------------------------------------------------------


class FakeSTT:
    def transcribe(self, audio: bytes) -> str:
        return "open youtube"


class MappingPlanner:
    def __init__(self, sequences: dict[str, ActionSequence]) -> None:
        self.sequences = sequences
        self.calls: list[str] = []

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        self.calls.append(transcript)
        return self.sequences[transcript]


class TriggeringController:
    """Fires one barge-in callback from inside the first dispatched step."""

    def __init__(self, trigger=None) -> None:  # noqa: ANN001 - test double
        self._trigger = trigger
        self.seen: list[Step] = []

    def execute(self, step: Step) -> StepResult:
        self.seen.append(step)
        if self._trigger is not None:
            trigger, self._trigger = self._trigger, None
            trigger()
        return StepResult(step=step, exit_code=0)


def _pipeline(
    planner: MappingPlanner,
    controller: TriggeringController,
    barge_in: BargeInController,
    events: list[HudEvent],
) -> Pipeline:
    return Pipeline(
        stt=FakeSTT(),
        planner=planner,
        executor=Executor(controller, abort_token=barge_in.abort_token),
        emit=events.append,
        barge_in=barge_in,
    )


def test_pipeline_abort_stops_the_sequence_and_leaves_partial_state_as_is() -> None:
    first = Step("xdg-open", {"target": "https://youtube.com"})
    never = Step("bash", {"command": "echo unreachable"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first, never])})
    barge_in, _, kill, token = _controller(InterruptLabel.ABORT)
    controller = TriggeringController(lambda: barge_in.observe("stop"))
    events: list[HudEvent] = []

    result = _pipeline(planner, controller, barge_in, events).handle_utterance(b"pcm")

    assert controller.seen == [first]
    assert [step_result.step for step_result in result.results] == [first]
    assert result.succeeded is False
    assert isinstance(result.interrupt, Abort)
    assert result.error is not None
    assert kill.calls == 1
    assert token.requested is True
    assert events[-1].state is HudState.STOPPED
    assert "abort" in (events[-1].detail or "").lower()


def test_pipeline_steer_aborts_then_replans_and_runs_the_new_sequence() -> None:
    old_first = Step("xdg-open", {"target": "https://youtube.com"})
    old_second = Step("bash", {"command": "echo old-unreachable"})
    new_first = Step("xdg-open", {"target": "https://firefox.com"})
    planner = MappingPlanner(
        {
            "open youtube": ActionSequence(steps=[old_first, old_second]),
            "open firefox instead": ActionSequence(steps=[new_first]),
        }
    )
    barge_in, _, kill, _ = _controller(InterruptLabel.STEER)
    controller = TriggeringController(
        lambda: barge_in.observe("open firefox instead")
    )
    events: list[HudEvent] = []

    result = _pipeline(planner, controller, barge_in, events).handle_utterance(b"pcm")

    assert controller.seen == [old_first, new_first]
    assert planner.calls == ["open youtube", "open firefox instead"]
    assert isinstance(result.interrupt, Steer)
    assert result.sequence == ActionSequence(steps=[new_first])
    assert [step_result.step for step_result in result.results] == [
        old_first,
        new_first,
    ]
    assert result.succeeded is True
    assert kill.calls == 1
    states = [event.state for event in events]
    assert HudState.STOPPED in states
    assert states[-1] is HudState.DONE


def test_pipeline_ignore_lets_the_sequence_finish_untouched() -> None:
    first = Step("xdg-open", {"target": "https://youtube.com"})
    second = Step("bash", {"command": "echo done"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first, second])})
    barge_in, classifier, kill, token = _controller(InterruptLabel.IGNORE)
    controller = TriggeringController(lambda: barge_in.observe("nice weather"))
    events: list[HudEvent] = []

    result = _pipeline(planner, controller, barge_in, events).handle_utterance(b"pcm")

    assert controller.seen == [first, second]
    assert result.succeeded is True
    assert result.interrupt is None
    assert classifier.calls == ["nice weather"]
    assert kill.calls == 0
    assert token.requested is False
    assert events[-1].state is HudState.DONE


def test_pipeline_enqueue_does_not_interrupt_and_delegates_the_goal() -> None:
    enqueued: list[str] = []

    def enqueue(goal: str) -> bool:
        enqueued.append(goal)
        return True

    first = Step("xdg-open", {"target": "https://youtube.com"})
    second = Step("bash", {"command": "echo done"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first, second])})
    barge_in, _, kill, token = _controller(
        InterruptLabel.ENQUEUE, enqueue=enqueue
    )
    controller = TriggeringController(
        lambda: barge_in.observe("when you're done, open music")
    )
    events: list[HudEvent] = []

    result = _pipeline(planner, controller, barge_in, events).handle_utterance(b"pcm")

    assert controller.seen == [first, second]
    assert result.succeeded is True
    assert result.interrupt is None
    assert enqueued == ["when you're done, open music"]
    assert kill.calls == 0
    assert token.requested is False
    assert events[-1].state is HudState.DONE


def test_pipeline_degraded_classifier_never_aborts_the_sequence() -> None:
    first = Step("xdg-open", {"target": "https://youtube.com"})
    second = Step("bash", {"command": "echo done"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first, second])})
    barge_in, _, kill, token = _controller(RuntimeError("classifier is down"))
    controller = TriggeringController(lambda: barge_in.observe("stop"))
    events: list[HudEvent] = []

    result = _pipeline(planner, controller, barge_in, events).handle_utterance(b"pcm")

    assert controller.seen == [first, second]
    assert result.succeeded is True
    assert result.interrupt is None
    assert kill.calls == 0
    assert token.requested is False
    assert barge_in.last_outcome is not None
    assert barge_in.last_outcome.decision.degraded is True
    assert events[-1].state is HudState.DONE


def test_pipeline_requires_the_executor_to_share_the_barge_in_abort_token() -> None:
    barge_in, _, _, _ = _controller(InterruptLabel.ABORT)
    other_token = AbortToken()

    with pytest.raises(ValueError):
        Pipeline(
            stt=FakeSTT(),
            planner=MappingPlanner({}),
            executor=Executor(TriggeringController(), abort_token=other_token),
            barge_in=barge_in,
        )


def test_pipeline_without_barge_in_never_touches_the_latch() -> None:
    first = Step("bash", {"command": "echo done"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first])})

    result = Pipeline(
        stt=FakeSTT(),
        planner=planner,
        executor=Executor(TriggeringController()),
    ).handle_utterance(b"pcm")

    assert result.succeeded is True
    assert result.interrupt is None


class FailingController:
    """A controller double: the first dispatched step fails, later ones succeed."""

    def __init__(self) -> None:
        self.seen: list[Step] = []

    def execute(self, step: Step) -> StepResult:
        self.seen.append(step)
        if len(self.seen) == 1:
            return StepResult(step=step, exit_code=3, stderr="boom")
        return StepResult(step=step, exit_code=0)


def test_a_steer_accepted_after_the_executors_final_check_still_replans() -> None:
    """A steer accepted in the completion race must still replan.

    Before the fix the success/failure branch keyed only on
    ``report.aborted`` (False here, because the latch was requested after
    the executor's final check), so the user's utterance was silently
    dropped. The controller's terminal state at ``execution_completed()``
    is authoritative for the turn.
    """

    old_step = Step("bash", {"command": "exit 3"})
    new_step = Step("xdg-open", {"target": "https://firefox.com"})
    planner = MappingPlanner(
        {
            "open youtube": ActionSequence(steps=[old_step]),
            "open firefox instead": ActionSequence(steps=[new_step]),
        }
    )
    barge_in, _, kill, token = _controller(InterruptLabel.STEER)
    controller = FailingController()
    def trigger(_index: int, _step: Step, _result: StepResult) -> None:
        barge_in.observe("open firefox instead")

    executor = Executor(
        controller,
        abort_token=barge_in.abort_token,
        on_escalation=trigger,
    )
    events: list[HudEvent] = []

    result = Pipeline(
        stt=FakeSTT(),
        planner=planner,
        executor=executor,
        emit=events.append,
        barge_in=barge_in,
    ).handle_utterance(b"pcm")

    assert planner.calls == ["open youtube", "open firefox instead"]
    assert [r.step for r in result.results] == [old_step, new_step]
    assert result.succeeded is True
    assert isinstance(result.interrupt, Steer)
    assert kill.calls == 1  # the steer latched the shared abort token mid-turn
    states = [event.state for event in events]
    assert HudState.STOPPED in states
    assert states[-1] is HudState.DONE


def test_an_abort_accepted_after_the_executors_final_check_is_never_success() -> None:
    """An abort accepted in the completion race must not report success.

    Even when the sequence already failed a step, the abort is the turn's
    verdict: the HUD shows the user's stop, not the tool failure.
    """

    failing = Step("bash", {"command": "exit 3"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[failing])})
    barge_in, _, kill, token = _controller(InterruptLabel.ABORT)
    controller = FailingController()
    def trigger(_index: int, _step: Step, _result: StepResult) -> None:
        barge_in.observe("stop")

    executor = Executor(
        controller,
        abort_token=barge_in.abort_token,
        on_escalation=trigger,
    )
    events: list[HudEvent] = []

    result = Pipeline(
        stt=FakeSTT(),
        planner=planner,
        executor=executor,
        emit=events.append,
        barge_in=barge_in,
    ).handle_utterance(b"pcm")

    assert isinstance(result.interrupt, Abort)
    assert result.succeeded is False
    assert result.error == "aborted by user"
    assert kill.calls == 1
    assert token.requested is True
    assert events[-1].state is HudState.STOPPED
    assert events[-1].detail == "aborted by user"


def test_pipeline_aborted_results_are_never_reported_as_success() -> None:
    first = Step("bash", {"command": "echo done"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[first])})
    barge_in, _, _, _ = _controller(InterruptLabel.ABORT)
    controller = TriggeringController(lambda: barge_in.observe("stop"))

    result = _pipeline(
        planner, controller, barge_in, []
    ).handle_utterance(b"pcm")

    assert result.succeeded is False
    assert result.error is not None


def test_runaway_steering_is_bounded() -> None:
    """A classifier stuck on `steer` must not replan forever."""

    class AlwaysSteeringController:
        def __init__(self) -> None:
            self.seen: list[Step] = []

        def execute(self, step: Step) -> StepResult:
            self.seen.append(step)
            barge_in.observe("steer again")
            return StepResult(step=step, exit_code=0)

    step = Step("bash", {"command": "echo step"})
    planner = MappingPlanner({"open youtube": ActionSequence(steps=[step])})
    planner.sequences["steer again"] = ActionSequence(steps=[step])
    barge_in, _, _, _ = _controller(*([InterruptLabel.STEER] * 10))
    controller = AlwaysSteeringController()

    result = _pipeline(
        planner, cast(TriggeringController, controller), barge_in, []
    ).handle_utterance(b"pcm")

    assert result.succeeded is False
    assert result.error is not None
    assert "steer limit" in result.error
    assert len(controller.seen) == 6  # initial run + five bounded replans


# --------------------------------------------------------------------------
# PopenRunner timeout path (still hermetic: fake process, no real spawn)
# --------------------------------------------------------------------------


class TimeoutProcess(FakeProcess):
    def __init__(self) -> None:
        super().__init__()
        self._timed_out = False

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if not self._timed_out:
            self._timed_out = True
            raise subprocess.TimeoutExpired(cmd=["sleep"], timeout=timeout or 0)
        return "", ""


def test_popen_runner_maps_timeout_to_timeout_expired_and_kills() -> None:
    process = TimeoutProcess()
    runner = PopenRunner(spawn=lambda argv, **kwargs: process)

    with pytest.raises(subprocess.TimeoutExpired):
        runner(["sleep", "99"], 0.01)

    assert process.killed is True


# --------------------------------------------------------------------------
# Ticket 27: reconfigure — swap the classifier for the NEXT observation
# --------------------------------------------------------------------------


def test_reconfigure_swaps_the_classifier_for_the_next_observation():
    """The swapped-in classifier classifies the next observe(); the swapped
    one saw nothing. FSM state and the abort latch are untouched."""
    controller, classifier, kill, _token = _controller(InterruptLabel.IGNORE)
    replacement = FakeClassifier(InterruptLabel.ABORT)

    controller.reconfigure(_as_classifier(replacement))

    controller.execution_started()
    outcome = controller.observe("stop now")
    assert isinstance(outcome.decision, Abort)
    assert classifier.calls == [], "the swapped-out classifier must see nothing"
    assert replacement.calls == ["stop now"]


def test_reconfigure_keeps_the_fsm_lifecycle_intact_across_the_swap():
    """A swap between executions neither aborts a fresh execution nor re-arms
    a dead one: the new execution starts from Idle with the new classifier."""
    controller, _classifier, kill, token = _controller(InterruptLabel.ABORT)
    # Two answers: the fake is consumed FIFO, so the second execution needs
    # its own ABORT to prove the swapped-in classifier still answers after a
    # completed sequence (a single answer would fall back to IGNORE).
    replacement = FakeClassifier(InterruptLabel.ABORT, InterruptLabel.ABORT)
    controller.reconfigure(_as_classifier(replacement))

    controller.execution_started()
    controller.observe("stop it")
    assert kill.calls == 1
    controller.execution_completed()
    assert controller.state == Idle()

    # A fresh execution with the same (reconfigured) controller aborts again.
    controller.execution_started()
    controller.observe("and again")
    controller.execution_completed()
    assert kill.calls == 2


def test_reconfigure_validates_the_classifier_shape_like_the_constructor():
    controller, classifier, _kill, _token = _controller(InterruptLabel.IGNORE)
    before = classifier

    with pytest.raises(ValueError):
        controller.reconfigure(cast(InterruptClassifier, object()))

    # A wrong shape swapped nothing: the original classifier still answers.
    controller.execution_started()
    controller.observe("still here")
    assert classifier.calls == ["still here"]
    assert controller.last_outcome is not None
    assert controller.last_outcome.decision.degraded is False
