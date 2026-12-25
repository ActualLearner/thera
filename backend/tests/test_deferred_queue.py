"""Deferred Queue: FIFO max-5, idle→Invoke, cancel, auto-drain (ticket 11).

The queue is a pure FSM (B6): ``reduce(state, event, now)`` returns the next
state plus an outcome; the caller applies the side effect (invoke, HUD emit).
These tests pin the transitions, the labelled degradations, the queue's
thread-safe facade, the voice/click cancel routes, and the Pipeline auto-drain.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import cast

import pytest

from thera.contracts import ActionSequence, HudState, InterruptLabel, Step, StepResult
from thera.execution.abort import AbortToken
from thera.execution.executor import Executor
from thera.execution.pipeline import Pipeline
from thera.interrupts.barge_in import BargeInController
from thera.keys import KeyLeg  # noqa: F401 — keys command leg values
from thera.queue.deferred import (
    QUEUE_LIMIT,
    CancelAll,
    CancelEverythingQueued,
    CancelGoal,
    CancelGoalCommand,
    CancelLast,
    Cancelled,
    CancelledAll,
    DeferredQueue,
    Dequeued,
    Dropped,
    EpisodesCommand,
    Executing,
    GoalSaid,
    Idle,
    InvalidSidecarCommand,
    InterruptCommand,
    InvokeGoalCommand,
    InvokeNow,
    KeysProbeCommand,
    KeysRemoveCommand,
    KeysSetCommand,
    KeysStatusCommand,
    NoChange,
    NothingQueued,
    NothingToCancel,
    NotAQueueCommand,
    Queued,
    QueueGoal,
    QueueSnapshot,
    SequenceFinished,
    SequenceStarted,
    SettingsSetCommand,
    SettingsStatusCommand,
    TakeNext,
    UtteranceCommand,
    VoiceIgnored,
    outcome_changes_snapshot,
    parse_sidecar_command,
    parse_voice_command,
    reduce,
)


# --------------------------------------------------------------------------
# Pure reducer: FIFO, max 5, labelled degradations
# --------------------------------------------------------------------------


def _goal(index: int) -> QueueGoal:
    return QueueGoal(id=f"g{index}", goal=f"goal {index}", queued_at=float(index))


def test_enqueue_while_idle_degrades_to_a_labelled_invoke() -> None:
    transition = reduce(Idle(), GoalSaid("open music", "g1"), now=10.0)

    assert isinstance(transition.outcome, InvokeNow)
    assert transition.outcome.goal == "open music"
    assert "idle" in transition.outcome.reason.lower()
    assert "invoke" in transition.outcome.reason.lower()
    assert transition.state == Idle(), "nothing was queued"
    assert transition.changed is False


def test_enqueue_while_executing_is_fifo_and_capped_at_five() -> None:
    state = reduce(Idle(), SequenceStarted(), now=0.0).state
    outcomes = []
    for i in range(QUEUE_LIMIT):
        transition = reduce(state, GoalSaid(f"goal {i}", f"g{i}"), now=float(i))
        state = transition.state
        outcomes.append(transition.outcome)

    assert all(isinstance(outcome, Queued) for outcome in outcomes)
    assert isinstance(state, Executing)
    assert [g.goal for g in state.goals] == [f"goal {i}" for i in range(QUEUE_LIMIT)]

    overflow = reduce(state, GoalSaid("too many", "g99"), now=99.0)

    assert isinstance(overflow.outcome, Dropped)
    assert "full" in overflow.outcome.reason.lower()
    assert str(QUEUE_LIMIT) in overflow.outcome.reason
    assert overflow.state == state, "a dropped goal must not disturb the queue"
    assert overflow.changed is False


def test_blank_and_non_string_goals_are_dropped_with_a_reason() -> None:
    state = reduce(Idle(), SequenceStarted(), now=0.0).state
    for bad in ("", "   ", 42, None, {"goal": "x"}):
        transition = reduce(state, GoalSaid(cast(str, bad), "g1"), now=1.0)
        assert isinstance(transition.outcome, Dropped), bad
        assert transition.outcome.reason
        assert transition.state == state


def test_take_next_drains_fifo_and_reports_an_empty_queue() -> None:
    state = Idle(goals=(_goal(1), _goal(2), _goal(3)))

    first = reduce(state, TakeNext(), now=0.0)
    assert isinstance(first.outcome, Dequeued)
    assert first.outcome.item == _goal(1)
    assert first.state == Idle(goals=(_goal(2), _goal(3)))

    second = reduce(first.state, TakeNext(), now=0.0)
    third = reduce(second.state, TakeNext(), now=0.0)
    empty = reduce(third.state, TakeNext(), now=0.0)
    assert isinstance(empty.outcome, NothingQueued)
    assert empty.state == Idle()
    assert empty.changed is False


def test_sequence_finish_returns_to_idle_and_keeps_pending_goals() -> None:
    executing = reduce(Idle(), SequenceStarted(), now=0.0).state
    queued = reduce(executing, GoalSaid("later", "g1"), now=0.0).state

    finished = reduce(queued, SequenceFinished(), now=1.0)

    assert finished.state == Idle(goals=(QueueGoal("g1", "later", 0.0),))
    assert isinstance(finished.outcome, NoChange)


def test_impossible_lifecycle_transitions_crash_immediately() -> None:
    with pytest.raises(AssertionError):
        reduce(Idle(), SequenceFinished(), now=0.0)
    with pytest.raises(AssertionError):
        reduce(Executing(), SequenceStarted(), now=0.0)
    with pytest.raises(AssertionError):
        reduce(Executing(goals=(_goal(1),)), TakeNext(), now=0.0)


def test_reduce_is_pure() -> None:
    state = Idle(goals=(_goal(1),))
    before = (state, state.goals)

    reduce(state, GoalSaid("next", "g2"), now=2.0)
    reduce(state, CancelGoal("g1"), now=2.0)
    reduce(state, TakeNext(), now=2.0)

    assert (state, state.goals) == before


def test_cancel_by_id_removes_only_that_item() -> None:
    state = Idle(goals=(_goal(1), _goal(2), _goal(3)))

    transition = reduce(state, CancelGoal("g2"), now=0.0)

    assert isinstance(transition.outcome, Cancelled)
    assert transition.outcome.item == _goal(2)
    assert transition.state == Idle(goals=(_goal(1), _goal(3)))
    assert transition.changed is True

    missing = reduce(transition.state, CancelGoal("nope"), now=0.0)
    assert isinstance(missing.outcome, NothingToCancel)
    assert "nope" in missing.outcome.reason
    assert missing.changed is False


def test_cancel_last_removes_the_newest_goal() -> None:
    state = Executing(goals=(_goal(1), _goal(2)))

    transition = reduce(state, CancelLast(), now=0.0)

    assert isinstance(transition.outcome, Cancelled)
    assert transition.outcome.item == _goal(2)
    assert transition.state == Executing(goals=(_goal(1),))

    empty = reduce(Idle(), CancelLast(), now=0.0)
    assert isinstance(empty.outcome, NothingToCancel)


def test_cancel_all_removes_every_goal_and_keeps_the_lifecycle_mode() -> None:
    state = Executing(goals=(_goal(1), _goal(2)))

    transition = reduce(state, CancelAll(source="voice: cancel all queued"), now=0.0)

    assert isinstance(transition.outcome, CancelledAll)
    assert transition.outcome.items == (_goal(1), _goal(2))
    assert transition.outcome.source == "voice: cancel all queued"
    assert transition.state == Executing(goals=())
    assert transition.changed is True


def test_cancel_all_with_nothing_queued_is_a_labelled_noop() -> None:
    transition = reduce(Idle(goals=()), CancelAll(), now=0.0)

    assert isinstance(transition.outcome, NothingToCancel)
    assert transition.state == Idle(goals=())
    assert transition.changed is False


def test_outcome_exhaustiveness_helper_rejects_a_future_variant() -> None:
    """B3: a new outcome variant must fail a test, not reach a run."""

    @dataclass(frozen=True)
    class FutureOutcome:
        note: str

    with pytest.raises(AssertionError):
        outcome_changes_snapshot(cast(object, FutureOutcome("not handled")))  # type: ignore[arg-type]


# --------------------------------------------------------------------------
# Voice cancel: a pre-classifier grammar (the frozen label set has no cancel)
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "transcript",
    [
        "cancel all queued",
        "cancel everything queued",
        "forget all queued",
        "forget everything in the queue",
        "Cancel Everything Queued!",
        "  cancel everything queued  ",
    ],
)
def test_cancel_everything_phrases_are_recognised(transcript: str) -> None:
    command = parse_voice_command(transcript)
    assert isinstance(command, CancelEverythingQueued), command


@pytest.mark.parametrize(
    "transcript",
    [
        "open chrome",
        "stop",
        "cancel",
        # One-goal phrasing is classifier territory: cancelling *everything*
        # because the user named one goal is worse than missing the grammar.
        "forget the queued one",
        "Forget the queued one.",
        "cancel the last queued task",
        "Cancel the queued goal!",
        "forget queued",
        "  CANCEL   THE QUEUED ONE  ",
        "cancel queued 3",
        "forget the queued email thread",
        "forget the queued one and open Gmail",
        "cancel the queued one please and then open music",
        "",
        42,
        None,
    ],
)
def test_non_cancel_utterances_are_left_for_the_interrupt_classifier(
    transcript: object,
) -> None:
    command = parse_voice_command(transcript)
    assert isinstance(command, NotAQueueCommand)


# --------------------------------------------------------------------------
# Facade: thread-safe state, HUD snapshots, click/voice cancellation
# --------------------------------------------------------------------------


class _Ids:
    """Deterministic id source for facade tests."""

    def __init__(self, *ids: str) -> None:
        self._ids = iter(ids)

    def __call__(self) -> str:
        return next(self._ids)


def test_facade_routes_idle_enqueue_to_invoke_without_a_snapshot() -> None:
    snapshots: list[QueueSnapshot] = []
    queue = DeferredQueue(emit=snapshots.append, id_factory=_Ids("g1"))

    outcome = queue.request("open music")

    assert isinstance(outcome, InvokeNow)
    assert queue.snapshot().goals == ()
    assert snapshots == [], "nothing changed, so no HUD frame is fabricated"


def test_facade_emits_a_snapshot_on_every_queue_change() -> None:
    snapshots: list[QueueSnapshot] = []
    queue = DeferredQueue(emit=snapshots.append, id_factory=_Ids("g1"))
    queue.sequence_started()

    queue.request("when done, open Gmail")
    queue.cancel("g1")

    assert len(snapshots) == 2
    assert [(g.id, g.goal) for g in snapshots[0].goals] == [
        ("g1", "when done, open Gmail")
    ]
    assert snapshots[1].goals == ()
    assert snapshots[0].frame() == {
        "queue": [{"id": "g1", "goal": "when done, open Gmail"}]
    }


def test_facade_enqueue_is_the_barge_in_seam_and_reports_full_honestly() -> None:
    queue = DeferredQueue(id_factory=_Ids("g0", *(f"g{i}" for i in range(1, 6))))
    queue.sequence_started()

    for i in range(QUEUE_LIMIT):
        assert queue.enqueue(f"goal {i}") is True

    assert queue.enqueue("overflow") is False
    assert len(queue.snapshot().goals) == QUEUE_LIMIT
    refusal = queue.last_outcome
    assert isinstance(refusal, Dropped)
    assert "full" in refusal.reason.lower()
    assert refusal.goal == "overflow"


def test_facade_enqueue_when_idle_is_honestly_not_queued() -> None:
    """M-A (final review): the drain loop may have exited between
    ``sequence_finished()`` and the caller's enqueue; an idle queue degrades
    to :class:`InvokeNow`, which the bool barge-in seam must NOT surface as
    "queued" — nothing invokes the goal, so claiming success would be a
    fabrication."""

    queue = DeferredQueue(id_factory=_Ids("g1"))

    assert queue.enqueue("open music") is False
    assert isinstance(queue.last_outcome, InvokeNow)
    assert queue.snapshot().goals == ()


def test_voice_cancel_everything_removes_all_goals_and_emits() -> None:
    snapshots: list[QueueSnapshot] = []
    queue = DeferredQueue(emit=snapshots.append, id_factory=_Ids("g1", "g2"))
    queue.sequence_started()
    queue.request("open Gmail")
    queue.request("mute notifications")
    snapshots.clear()

    outcome = queue.voice_cancel("cancel everything queued")

    assert isinstance(outcome, CancelledAll)
    assert [g.goal for g in outcome.items] == ["open Gmail", "mute notifications"]
    assert queue.snapshot().goals == ()
    assert [len(s.goals) for s in snapshots] == [0]


def test_voice_cancel_one_goal_phrasing_is_left_for_the_classifier() -> None:
    """\"forget the queued one\" no longer claims cancel-everything: only an
    explicit everything-form is a queue command, so the newest-only and
    specific-goal phrasings reach the interrupt classifier instead of
    cancelling more than was asked."""

    snapshot: list[QueueSnapshot] = []
    queue = DeferredQueue(emit=snapshot.append, id_factory=_Ids("g1", "g2"))
    queue.sequence_started()
    queue.request("open Gmail")
    queue.request("mute notifications")
    snapshot.clear()

    outcome = queue.voice_cancel("forget the queued one")

    assert isinstance(outcome, VoiceIgnored)
    assert len(queue.snapshot().goals) == 2, "nothing was cancelled"
    assert snapshot == [], "no fabricated HUD frame"


def test_voice_non_command_is_ignored_without_touching_the_queue() -> None:
    queue = DeferredQueue(id_factory=_Ids("g1"))
    queue.sequence_started()
    queue.request("open Gmail")

    outcome = queue.voice_cancel("open chrome")

    assert isinstance(outcome, VoiceIgnored)
    assert [g.goal for g in queue.snapshot().goals] == ["open Gmail"]


def test_click_cancel_command_is_parsed_and_applied() -> None:
    queue = DeferredQueue(id_factory=_Ids("g1"))
    queue.sequence_started()
    queue.request("open Gmail")

    outcome = queue.handle_command('{"type":"cancel_goal","goal_id":"g1"}')

    assert isinstance(outcome, Cancelled)
    assert queue.snapshot().goals == ()


def test_malformed_sidecar_commands_degrade_without_raising() -> None:
    for line in (
        "not json",
        "[]",
        "{}",
        '{"type":"unknown"}',
        '{"type":"cancel_goal"}',
        '{"type":"invoke"}',
        '{"type":"invoke","goal":123}',
        '{"type":"invoke","goal":"   "}',
        '{"type":"utterance"}',
        '{"type":"utterance","transcript":"  "}',
    ):
        command = parse_sidecar_command(line)
        assert isinstance(command, InvalidSidecarCommand), line
        assert command.reason

    assert parse_sidecar_command('{"type":"cancel_goal","goal_id":"g9"}') == (
        CancelGoalCommand("g9")
    )


def test_invoke_and_utterance_command_lines_parse_to_typed_commands() -> None:
    """The ticket-19 stdin lines: runtime typed-goal entry and the
    transcript-level barge-in (both string-validated, whitespace-stripped)."""
    assert parse_sidecar_command(
        '{"type":"invoke","goal":"  open the browser "}'
    ) == InvokeGoalCommand("open the browser")
    assert parse_sidecar_command(
        '{"type":"utterance","transcript":" stop "}'
    ) == UtteranceCommand("stop")


def test_the_interrupt_line_parses_to_the_explicit_interrupt_command() -> None:
    """Ticket 24: Stop / Alt+M has no transcript and no classifier."""
    assert parse_sidecar_command('{"type":"interrupt"}') == InterruptCommand()


def test_the_episodes_line_parses_to_a_bounded_read_request() -> None:
    """Ticket 25: the Memory page asks the backend for real stored rows.

    The default is a bounded page (200), an explicit limit is clamped to a
    sane maximum, and a malformed limit is a labelled invalid line — never a
    silent default that could read the whole store.
    """
    assert parse_sidecar_command('{"type":"episodes"}') == EpisodesCommand(200)
    assert parse_sidecar_command('{"type":"episodes","limit":5}') == EpisodesCommand(5)
    assert parse_sidecar_command('{"type":"episodes","limit":99999}') == EpisodesCommand(1000)
    for bad in ('{"type":"episodes","limit":0}', '{"type":"episodes","limit":"5"}',
                '{"type":"episodes","limit":true}'):
        assert isinstance(parse_sidecar_command(bad), InvalidSidecarCommand), bad


def test_the_keys_status_line_parses_to_a_unit_command() -> None:
    """Ticket 27: the Settings page's keys read is a parameterless command."""
    assert parse_sidecar_command('{"type":"keys_status"}') == KeysStatusCommand()


def test_the_keys_set_line_parses_a_typed_leg_and_key() -> None:
    assert parse_sidecar_command(
        '{"type":"keys_set","leg":"stt","key":"sample-key"}'
    ) == KeysSetCommand(leg=KeyLeg.STT, key="sample-key")


def test_the_keys_set_line_rejects_a_bad_leg_and_names_no_key() -> None:
    for line in (
        '{"type":"keys_set"}',
        '{"type":"keys_set","leg":"toaster","key":"sample-key"}',
        '{"type":"keys_set","leg":9,"key":"sample-key"}',
    ):
        outcome = parse_sidecar_command(line)
        assert isinstance(outcome, InvalidSidecarCommand), line
        # The leg domain is named; a malformed leg value is never echoed
        # (it could be a key pasted into the wrong field).
        assert "stt" in outcome.reason and "planner" in outcome.reason, line
        assert "toaster" not in outcome.reason and "9" not in outcome.reason, line


def test_the_keys_set_line_rejects_a_blank_key_and_never_echoes_it() -> None:
    secret = "sample-never-echo-this"
    for line in (
        '{"type":"keys_set","leg":"stt"}',
        f'{{"type":"keys_set","leg":"stt","key":"{secret}"}}'.replace(
            secret, "   "
        ),
        '{"type":"keys_set","leg":"stt","key":42}',
        '{"type":"keys_set","leg":"stt","key":null}',
    ):
        outcome = parse_sidecar_command(line)
        assert isinstance(outcome, InvalidSidecarCommand), line
        assert "key" in outcome.reason, line
        if secret.strip():
            assert secret not in outcome.reason, line


def test_the_keys_remove_and_probe_lines_parse_a_typed_leg() -> None:
    assert parse_sidecar_command(
        '{"type":"keys_remove","leg":"classifier"}'
    ) == KeysRemoveCommand(leg=KeyLeg.CLASSIFIER)
    assert parse_sidecar_command(
        '{"type":"keys_probe","leg":"planner"}'
    ) == KeysProbeCommand(leg=KeyLeg.PLANNER)
    for line in (
        '{"type":"keys_remove"}',
        '{"type":"keys_remove","leg":"storage"}',
        '{"type":"keys_probe"}',
        '{"type":"keys_probe","leg":true}',
    ):
        assert isinstance(parse_sidecar_command(line), InvalidSidecarCommand), line


def test_non_queue_command_lines_never_reach_the_queue_fsm() -> None:
    """`DeferredQueue.handle_command` stays a queue-relevant surface: the
    invoke/utterance/interrupt lines are the composition entry's to dispatch."""
    queue = DeferredQueue(id_factory=_Ids("g1"))
    for line in (
        '{"type":"invoke","goal":"open the browser"}',
        '{"type":"utterance","transcript":"stop"}',
        '{"type":"interrupt"}',
        '{"type":"episodes","limit":5}',
        '{"type":"keys_status"}',
        '{"type":"settings_status"}',
        '{"type":"settings_set","field":"voice_capture","value":true}',
    ):
        outcome = queue.handle_command(line)
        assert isinstance(outcome, InvalidSidecarCommand), line
        # The keys lines are labelled by name, never by their (secret)
        # payload — the queue-side rejection carries no key material.
        if "keys_" in line:
            assert "keys" in outcome.reason, line
        elif "settings_" in line:
            assert "settings" in outcome.reason, line
        else:
            assert "composition entry" in outcome.reason, line
    assert len(queue) == 0


def test_settings_lines_parse_a_typed_field_and_scalar_value() -> None:
    """Ticket 26: the Settings page writes one typed field at a time."""
    assert parse_sidecar_command('{"type":"settings_status"}') == SettingsStatusCommand()
    assert parse_sidecar_command(
        '{"type":"settings_set","field":"voice_capture","value":true}'
    ) == SettingsSetCommand(field="voice_capture", value=True)
    assert parse_sidecar_command(
        '{"type":"settings_set","field":"input_modes","value":"wake-word"}'
    ) == SettingsSetCommand(field="input_modes", value="wake-word")


def test_settings_lines_reject_bad_envelopes_without_echoing_values() -> None:
    secret = "sample-settings-secret-value"
    for line in (
        '{"type":"settings_set"}',
        '{"type":"settings_set","field":"","value":true}',
        '{"type":"settings_set","field":9,"value":true}',
        '{"type":"settings_set","field":"voice_capture"}',
        '{"type":"settings_set","field":"voice_capture","value":null}',
        '{"type":"settings_set","field":"voice_capture","value":{"nested":"sample-settings-secret-value"}}',
    ):
        outcome = parse_sidecar_command(line)
        assert isinstance(outcome, InvalidSidecarCommand), line
        assert secret not in outcome.reason, line


def test_concurrent_enqueues_never_exceed_the_cap() -> None:
    """The audio/STT and shell threads can race; the lock must hold the cap."""
    queue = DeferredQueue()
    queue.sequence_started()
    barrier = threading.Barrier(10)
    accepted: list[bool] = []

    def worker(index: int) -> None:
        barrier.wait()
        accepted.append(queue.enqueue(f"goal {index}"))

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(2.0)

    assert sum(accepted) == QUEUE_LIMIT
    assert len(queue) == QUEUE_LIMIT


def test_snapshot_is_a_typed_wire_frame_the_hud_already_consumes() -> None:
    item = QueueGoal("b1", "open Gmail", 1.0)
    snapshot = QueueSnapshot((item,))

    assert snapshot.frame() == {"queue": [{"id": "b1", "goal": "open Gmail"}]}


# --------------------------------------------------------------------------
# Pipeline integration: enqueue during execution -> auto-drain afterwards
# --------------------------------------------------------------------------


class FakeSTT:
    def __init__(self, transcript: str = "open youtube") -> None:
        self.transcript = transcript

    def transcribe(self, audio: bytes) -> str:
        return self.transcript


class MappingPlanner:
    def __init__(self, sequences: dict[str, ActionSequence]) -> None:
        self.sequences = sequences
        self.calls: list[str] = []

    def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
        self.calls.append(transcript)
        return self.sequences[transcript]


class TriggeringController:
    """Fires one barge-in callback from inside the first dispatched step."""

    def __init__(self, trigger) -> None:  # noqa: ANN001 - test double
        self._trigger = trigger
        self.seen: list[Step] = []

    def execute(self, step: Step) -> StepResult:
        self.seen.append(step)
        if self._trigger is not None:
            trigger, self._trigger = self._trigger, None
            trigger()
        return StepResult(step=step, exit_code=0)


class FixedClassifier:
    def __init__(self, label: InterruptLabel) -> None:
        self.label = label
        self.calls: list[str] = []

    def classify_interrupt(self, transcript: str) -> InterruptLabel:
        self.calls.append(transcript)
        return self.label


def _barge_in_queue(
    label: InterruptLabel, queue: DeferredQueue, token: AbortToken
) -> BargeInController:
    return BargeInController(
        FixedClassifier(label),
        abort_token=token,
        enqueue=queue.enqueue,
    )


def test_pipeline_auto_drains_a_goal_enqueued_during_execution() -> None:
    first = Step("xdg-open", {"target": "https://youtube.com"})
    music = Step("xdg-open", {"target": "https://music.example"})
    snapshots: list[QueueSnapshot] = []
    queue = DeferredQueue(emit=snapshots.append, id_factory=_Ids("g1"))
    token = AbortToken()
    barge_in = _barge_in_queue(InterruptLabel.ENQUEUE, queue, token)
    controller = TriggeringController(
        lambda: barge_in.observe("open music")
    )
    events: list = []
    pipeline = Pipeline(
        stt=FakeSTT(),
        planner=MappingPlanner(
            {
                "open youtube": ActionSequence(steps=[first]),
                "open music": ActionSequence(steps=[music]),
            }
        ),
        executor=Executor(controller, abort_token=token),
        emit=events.append,
        barge_in=barge_in,
        deferred_queue=queue,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert [step.args.get("target") for step in controller.seen] == [
        "https://youtube.com",
        "https://music.example",
    ]
    assert result.succeeded is True
    assert [r.transcript for r in result.drained] == ["open music"]
    assert queue.snapshot().goals == ()
    # HUD saw the goal appear and then disappear as it ran.
    assert [len(s.goals) for s in snapshots] == [1, 0]
    assert events[-1].state is HudState.DONE


def test_pipeline_drains_multiple_queued_goals_in_fifo_order() -> None:
    steps = {
        "open first": Step("xdg-open", {"target": "https://first.example"}),
        "open second": Step("xdg-open", {"target": "https://second.example"}),
        "open third": Step("xdg-open", {"target": "https://third.example"}),
    }
    queue = DeferredQueue(id_factory=_Ids("g1", "g2"))
    token = AbortToken()
    barge_in = _barge_in_queue(InterruptLabel.ENQUEUE, queue, token)
    already_enqueued = {"done": False}

    class QueueingController:
        def __init__(self) -> None:
            self.seen: list[Step] = []

        def execute(self, step: Step) -> StepResult:
            self.seen.append(step)
            if not already_enqueued["done"]:
                already_enqueued["done"] = True
                barge_in.observe("open second")
                barge_in.observe("open third")
            return StepResult(step=step, exit_code=0)

    controller = QueueingController()
    pipeline = Pipeline(
        stt=FakeSTT("open first"),
        planner=MappingPlanner(
            {name: ActionSequence(steps=[step]) for name, step in steps.items()}
        ),
        executor=Executor(controller, abort_token=token),
        barge_in=barge_in,
        deferred_queue=queue,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert [step.args["target"] for step in controller.seen] == [
        "https://first.example",
        "https://second.example",
        "https://third.example",
    ]
    assert [r.transcript for r in result.drained] == ["open second", "open third"]
    assert queue.snapshot().goals == ()


def test_pipeline_keeps_draining_after_a_queued_goal_fails_planning() -> None:
    first = Step("xdg-open", {"target": "https://first.example"})
    third = Step("xdg-open", {"target": "https://third.example"})
    queue = DeferredQueue(id_factory=_Ids("g1", "g2"))
    token = AbortToken()
    barge_in = _barge_in_queue(InterruptLabel.ENQUEUE, queue, token)
    enqueued = {"done": False}

    class Controller:
        def __init__(self) -> None:
            self.seen: list[Step] = []

        def execute(self, step: Step) -> StepResult:
            self.seen.append(step)
            if not enqueued["done"]:
                enqueued["done"] = True
                barge_in.observe("open broken")
                barge_in.observe("open third")
            return StepResult(step=step, exit_code=0)

    class FailingOnePlanner(MappingPlanner):
        def plan(self, transcript: str, pc_profile: dict | None = None) -> ActionSequence:
            self.calls.append(transcript)
            if transcript == "open broken":
                raise RuntimeError("planner is down")
            return self.sequences[transcript]

    controller = Controller()
    pipeline = Pipeline(
        stt=FakeSTT("open first"),
        planner=FailingOnePlanner(
            {
                "open first": ActionSequence(steps=[first]),
                "open third": ActionSequence(steps=[third]),
            }
        ),
        executor=Executor(controller, abort_token=token),
        barge_in=barge_in,
        deferred_queue=queue,
    )

    result = pipeline.handle_utterance(b"pcm")

    assert [step.args["target"] for step in controller.seen] == [
        "https://first.example",
        "https://third.example",
    ]
    assert [r.transcript for r in result.drained] == ["open broken", "open third"]
    assert result.drained[0].succeeded is False
    assert result.drained[1].succeeded is True
    assert queue.snapshot().goals == ()


def test_queue_only_injected_when_the_seam_is_complete() -> None:
    class HalfQueue:
        def sequence_started(self) -> None:
            pass

    with pytest.raises(ValueError, match="deferred_queue"):
        Pipeline(
            stt=FakeSTT(),
            planner=MappingPlanner({}),
            executor=Executor(TriggeringController(None)),
            deferred_queue=cast(DeferredQueue, HalfQueue()),
        )
