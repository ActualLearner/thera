"""B3 exhaustiveness proofs (ticket 17): a new variant fails a test, not a run.

Each test iterates the *live* enum or union through an exhaustive ``match``
with :func:`typing.assert_never` as the unreachable arm, so adding a variant
without classifying it fails here at test time — and, where the subject is a
closed union of ``@final`` variants, statically under the mypy gate too.

``DeathPlan`` (``src-tauri/src/sidecar.rs``) is the one ticket-17 union this
suite does not cover: it is Rust-side, and its two ``match plan`` sites have no
wildcard arm, so a new variant fails to *compile* — the language guarantee B3
asks tests to provide. That location is recorded in ADR-0008 §4.
"""

from types import UnionType
from typing import assert_never, cast, get_args, get_origin, get_type_hints

from thera.audio.capture import (
    CaptureCause,
    MicCaptureStarted,
    MicCaptureDegraded,
    SilenceTurn,
    SpeechTurnDispatched,
    start_mic_capture,
)
from thera.audio.endpointing import EndpointDecision, EndpointReason
from thera.composition import (
    CompositionApp,
    EpisodesListed,
    EpisodesOutcome,
    EpisodesUnavailable,
    InterruptRequested,
    KeysChanged,
    KeysListed,
    KeysOutcome,
    KeysProbeStarted,
    KeysUnavailable,
    SettingsChanged,
    SettingsListed,
    SettingsOutcome,
    SettingsUnavailable,
    TypedGoalDropped,
    TypedGoalQueued,
    TypedGoalOutcome,
    TypedGoalStarted,
)
from thera.interrupts.barge_in import (
    Abort,
    Enqueue,
    Ignore,
    InterruptDecision,
    InterruptOutcome,
    Steer,
    decision_from_label,
)
from thera.keys import KeyLeg
from thera.queue.deferred import (
    EpisodesCommand,
    InterruptCommand,
    InvalidSidecarCommand,
    InvokeGoalCommand,
    CancelGoalCommand,
    KeysProbeCommand,
    KeysRemoveCommand,
    KeysSetCommand,
    KeysStatusCommand,
    UtteranceCommand,
    SettingsSetCommand,
    SettingsStatusCommand,
    parse_sidecar_command,
)
from thera.contracts import InterruptLabel
from thera.settings import SettingsStatus


def test_interrupt_label_dispatch_is_exhaustive() -> None:
    """Every InterruptLabel maps to exactly one decision variant (ticket 03/10)."""

    for label in InterruptLabel:
        expected: type[InterruptDecision]
        match label:
            case InterruptLabel.ABORT:
                expected = Abort
            case InterruptLabel.STEER:
                expected = Steer
            case InterruptLabel.ENQUEUE:
                expected = Enqueue
            case InterruptLabel.IGNORE:
                expected = Ignore
            case _ as unreachable:
                assert_never(unreachable)

        decision = decision_from_label(label, "stop")
        assert type(decision) is expected
        assert decision.label is label


def test_classifier_evidence_space_is_exhaustive() -> None:
    """The evidence space behind CompletenessVerdict is exactly three-valued.

    ``EndpointDecision.classifier_evidence`` is True (positive completeness —
    the only accelerating value), False (negative *or* degraded: the frozen
    contract conflates them), or None (not consulted / unavailable). The
    three-valued shape is derived from the *live* annotation, not restated:
    if the contract ever widens past ``bool | None``, this canary fires
    instead of the change silently re-shaping endpoint semantics.
    """

    evidence_type = get_type_hints(EndpointDecision)["classifier_evidence"]
    assert get_origin(evidence_type) is UnionType, (
        f"classifier_evidence narrowed below a union: {evidence_type!r}"
    )
    variants = set(get_args(evidence_type))
    assert variants == {bool, type(None)}, (
        f"classifier_evidence widened past bool | None: {evidence_type!r}; "
        "endpoint acceleration and CompletenessVerdict semantics must be "
        "re-shaped deliberately, not drifted into"
    )

    values: list[bool | None] = []
    if type(None) in variants:
        values.append(None)
    if bool in variants:
        values.extend([True, False])

    role: str
    for evidence in values:
        match evidence:
            case True:
                role = "accelerator"
            case False:
                role = "no acceleration"
            case None:
                role = "not consulted"
            case _ as unreachable:  # pragma: no cover - pinned union above
                assert_never(unreachable)
        assert role


def test_endpoint_reason_space_is_exhaustive() -> None:
    """Every EndpointReason classifies; only CLASSIFIER is the accelerator."""

    accelerated_reasons = set()
    for reason in EndpointReason:
        match reason:
            case EndpointReason.VAD_FLOOR:
                pass
            case EndpointReason.CLASSIFIER:
                accelerated_reasons.add(reason)
            case EndpointReason.SOURCE_ENDED | EndpointReason.SOURCE_FAILED:
                pass
            case _ as unreachable:
                assert_never(unreachable)

        decision = EndpointDecision(fired=True, reason=reason)
        assert decision.accelerated is (reason is EndpointReason.CLASSIFIER)

    assert accelerated_reasons == {EndpointReason.CLASSIFIER}


def test_settings_status_space_is_exhaustive() -> None:
    """Every SettingsStatus is either the healthy OK or a labelled fallback."""

    degraded_statuses = set()
    for status in SettingsStatus:
        match status:
            case SettingsStatus.OK:
                pass
            case (
                SettingsStatus.MISSING
                | SettingsStatus.CORRUPT
                | SettingsStatus.UNREADABLE
            ):
                degraded_statuses.add(status)
            case _ as unreachable:
                assert_never(unreachable)

    assert degraded_statuses == {
        SettingsStatus.MISSING,
        SettingsStatus.CORRUPT,
        SettingsStatus.UNREADABLE,
    }


def test_the_interrupt_decision_union_is_closed() -> None:
    """InterruptDecisionUnion's cast sites rely on exactly these four variants.

    A fifth subclass of InterruptDecision must fail here *and* force an update
    to ``InterruptDecisionUnion`` — otherwise the exhaustive matches that
    dispatch on the alias would silently trust an incomplete type.
    """

    variants = {cls.label for cls in InterruptDecision.__subclasses__()}
    assert InterruptDecision.__subclasses__() == [Abort, Steer, Enqueue, Ignore]
    assert variants == set(InterruptLabel)


# ---------------------------------------------------------------------------
# Ticket 19 unions: the stdin sidecar commands, the typed-goal outcomes, and
# the capture start/turn values — each dispatched exhaustively at least once
# (B3), with the live annotation as the closure witness.
# ---------------------------------------------------------------------------


def test_the_sidecar_command_union_is_closed() -> None:
    """Exactly the twelve stdin commands; a new command line must parse into a
    thirteenth variant (and be dispatched everywhere) or this fails."""

    variants = set(get_type_hints(parse_sidecar_command)["return"].__args__)
    assert variants == {
        CancelGoalCommand,
        InvokeGoalCommand,
        UtteranceCommand,
        InterruptCommand,
        EpisodesCommand,
        KeysStatusCommand,
        KeysSetCommand,
        KeysRemoveCommand,
        KeysProbeCommand,
        SettingsStatusCommand,
        SettingsSetCommand,
        InvalidSidecarCommand,
    }

    for command in (
        CancelGoalCommand("g1"),
        InvokeGoalCommand("goal"),
        UtteranceCommand("stop"),
        InterruptCommand(),
        EpisodesCommand(50),
        KeysStatusCommand(),
        KeysSetCommand(KeyLeg.STT, "sample-key"),
        KeysRemoveCommand(KeyLeg.PLANNER),
        KeysProbeCommand(KeyLeg.CLASSIFIER),
        SettingsStatusCommand(),
        SettingsSetCommand("voice_capture", True),
        InvalidSidecarCommand("reason"),
    ):
        match command:
            case CancelGoalCommand(goal_id=goal_id):
                role = "hud cancel"
                assert goal_id
            case InvokeGoalCommand(goal=goal):
                role = "typed goal"
                assert goal
            case UtteranceCommand(transcript=transcript):
                role = "barge-in"
                assert transcript
            case InterruptCommand():
                role = "explicit interrupt"
            case EpisodesCommand(limit=limit):
                role = "memory read"
                assert limit > 0
            case KeysStatusCommand():
                role = "keys read"
            case KeysSetCommand(leg=leg, key=key):
                role = "keys store"
                assert key
                assert isinstance(leg, KeyLeg)
            case KeysRemoveCommand() | KeysProbeCommand():
                role = "keys store"
                assert isinstance(command.leg, KeyLeg)
            case SettingsStatusCommand():
                role = "settings read"
            case SettingsSetCommand(field=field_name, value=value):
                role = "settings write"
                assert field_name
                assert type(value) is bool or isinstance(value, str)
            case InvalidSidecarCommand():
                role = "degraded"
            case _ as unreachable:
                assert_never(unreachable)
        assert role


def test_the_typed_goal_outcome_surface_is_exhaustive() -> None:
    """``stdin_command``'s outcome surface names exactly these arms = what a
    caller must handle to consume a stdin line (the queue outcome union,
    invalid lines, the typed-goal outcomes, barge-in outcomes, the ticket-25
    episodes outcomes, the ticket-27 keys outcomes, and the ticket-26
    settings outcomes)."""

    from thera.interrupts.barge_in import InterruptOutcome
    from thera.queue.deferred import (
        InvalidSidecarCommand as _Invalid,
        QueueOutcome,
    )

    # get_type_hints flattens the two aliases, so the witness is the flattened
    # space: every QueueOutcome variant + invalid + typed + barge-in + memory
    # + keys outcomes.
    arms = set(get_type_hints(CompositionApp.stdin_command)["return"].__args__)
    assert arms == (
        set(get_args(QueueOutcome))
        | {_Invalid}
        | set(get_args(TypedGoalOutcome))
        | {InterruptOutcome}
        | {InterruptRequested}
        | set(get_args(EpisodesOutcome))
        | set(get_args(KeysOutcome))
        | set(get_args(SettingsOutcome))
    )

    for outcome in (
        TypedGoalStarted("goal"),
        TypedGoalQueued("goal", "reason"),
        TypedGoalDropped("goal", "reason"),
    ):
        match outcome:
            case TypedGoalStarted(goal=goal):
                role = "worker thread now"
                assert goal
            case TypedGoalQueued():
                role = "deferred FIFO"
            case TypedGoalDropped():
                role = "refused"
                assert outcome.reason
            case _ as unreachable:
                assert_never(unreachable)
        assert role


def test_the_episodes_outcome_union_is_closed() -> None:
    """Ticket 25: one memory read either lists real rows or names why it
    cannot; both arms are dispatched here so a third arm fails first."""
    assert set(get_args(EpisodesOutcome)) == {EpisodesListed, EpisodesUnavailable}
    for outcome in (
        EpisodesListed(count=2, readable=True),
        EpisodesUnavailable(reason="episode store is not wired"),
    ):
        match outcome:
            case EpisodesListed(count=count):
                role = "rows listed"
                assert count >= 0
            case EpisodesUnavailable(reason=reason):
                role = "labelled"
                assert reason
            case _ as unreachable:
                assert_never(unreachable)
        assert role


def test_the_keys_outcome_union_is_closed() -> None:
    """Ticket 27: a keys command lists, changes, starts a probe, or names why
    it could not; every arm is dispatched here so a fifth fails first."""
    assert set(get_args(KeysOutcome)) == {
        KeysListed,
        KeysChanged,
        KeysProbeStarted,
        KeysUnavailable,
    }
    for outcome in (
        KeysListed(count=2),
        KeysChanged(leg=KeyLeg.STT, present=True, reason=None),
        KeysProbeStarted(leg=KeyLeg.STT),
        KeysUnavailable(reason="no keys frame sink wired"),
    ):
        match outcome:
            case KeysListed(count=count):
                role = "keys read"
                assert count >= 0
            case KeysChanged(leg=leg, present=present):
                role = "keys store"
                assert isinstance(leg, KeyLeg)
                assert present in (True, False)
            case KeysProbeStarted(leg=leg):
                role = "probe off the stdin loop"
                assert isinstance(leg, KeyLeg)
            case KeysUnavailable(reason=reason):
                role = "labelled"
                assert reason
            case _ as unreachable:
                assert_never(unreachable)
        assert role


def test_the_settings_outcome_union_is_closed() -> None:
    """Ticket 26: a settings command lists, changes, or names why it could
    not; every arm is dispatched here so a fourth fails first."""
    assert set(get_args(SettingsOutcome)) == {
        SettingsListed,
        SettingsChanged,
        SettingsUnavailable,
    }
    for outcome in (
        SettingsListed(),
        SettingsChanged(field="voice_capture", saved=True, reason=None),
        SettingsChanged(field="voice_capture", saved=False, reason="read-only disk"),
        SettingsUnavailable(reason="no settings frame sink wired"),
    ):
        match outcome:
            case SettingsListed():
                role = "settings read"
            case SettingsChanged(field=field_name, saved=saved):
                role = "settings write"
                assert field_name
                assert saved in (True, False)
            case SettingsUnavailable(reason=reason):
                role = "labelled"
                assert reason
            case _ as unreachable:
                assert_never(unreachable)
        assert role


def test_the_capture_start_union_is_closed_and_exhaustively_dispatched() -> None:
    """``start_mic_capture`` returns exactly started-or-degraded; the boot
    site must classify both (a new variant fails here first)."""

    variants = set(get_type_hints(start_mic_capture)["return"].__args__)
    assert variants == {MicCaptureStarted, MicCaptureDegraded}

    from thera.audio.capture import (
        FrameReader,
        MicCaptureService,
        SpeechFlags,
    )
    from thera.execution.pipeline import PipelineResult

    service = MicCaptureService(
        on_turn=lambda source: cast("PipelineResult", object()),
        frames=cast("FrameReader", []),
        flags=cast("SpeechFlags", []),
        log=lambda _line: None,
    )
    for start in (
        MicCaptureStarted(service),
        MicCaptureDegraded(CaptureCause.NO_DEVICE, "no input device"),
    ):
        match start:
            case MicCaptureStarted():
                role = "capture loop running"
            case MicCaptureDegraded(cause=cause):
                role = "typed path only"
                assert isinstance(cause, CaptureCause)
            case _ as unreachable:
                assert_never(unreachable)
        assert role
