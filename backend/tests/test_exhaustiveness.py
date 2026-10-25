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
from typing import assert_never, get_args, get_origin, get_type_hints

from thera.audio.endpointing import EndpointDecision, EndpointReason
from thera.interrupts.barge_in import (
    Abort,
    Enqueue,
    Ignore,
    InterruptDecision,
    Steer,
    decision_from_label,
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
