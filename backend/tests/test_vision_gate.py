"""Vision Gate + Tier-2 ``screenshot`` tool (ticket 14, ADR-0005/0006).

Every seam is injected: the grounding result, the settings values, the frame
capture, and the vision locator. No test here opens a display, reads
``~/.thera``, or calls a model — the live capture path is deliberately
unverified headlessly (there is no display session in CI).
"""

from __future__ import annotations

from typing import Any, assert_never, cast

import pytest

from thera.chatlog import ChatLog, RecordKind, VisionRecord, chat_frame, record_to_wire
from thera.contracts import CapabilityProfile, GroundingMethod, GroundingResult, Step
from thera.settings import SettingsStore, SettingsValues
from thera.vision.gate import (
    VISION_COST_DISCLOSURE,
    Allowed,
    Blocked,
    ToolTier,
    VisionGateDecision,
    VisionBlockedReason,
    decide_vision,
    enable_vision,
)
from thera.vision.notice import VisionNotice
from thera.vision.screenshot import (
    CapturedFrame,
    CaptureFailed,
    LocateFailed,
    Point,
    ScreenshotTool,
    VisionBlocked,
    VisionFailed,
    VisionOutcome,
    VisionLocator,
    FrameCapture,
    VisionFailureReason,
    VisionLocated,
)

# --------------------------------------------------------------------------
# Fixtures / fakes
# --------------------------------------------------------------------------


def _settings(**changes) -> SettingsValues:
    return SettingsValues(**changes)


def _figma_profile() -> CapabilityProfile:
    return CapabilityProfile(
        app="figma",
        has_cli=None,
        has_dom=False,
        has_a11y=False,
        is_canvas=True,
        keyed_by="session",
    )


def _no_grounding() -> GroundingResult:
    return GroundingResult(found=False)


def _grounded() -> GroundingResult:
    return GroundingResult(found=True, x=10, y=20, method=GroundingMethod.DOM)


def _describe(decision: VisionGateDecision) -> str:
    """Exhaustive consumer used as the B3 evidence for the gate union."""
    match decision:
        case Allowed():
            return "allowed"
        case Blocked() as blocked:
            return blocked.reason.value
        case _ as unreachable:
            assert_never(unreachable)


def _describe_outcome(outcome: VisionOutcome) -> str:
    """Exhaustive consumer used as the B3 evidence for the tool-result union."""
    match outcome:
        case VisionLocated():
            return "located"
        case VisionBlocked():
            return "blocked"
        case VisionFailed():
            return "failed"
        case _ as unreachable:
            assert_never(unreachable)


class FakeCapture:
    """Counts capture calls and returns an injected outcome (or raises)."""

    def __init__(self, outcome: object = None, exc: Exception | None = None) -> None:
        self.calls = 0
        self._outcome = outcome
        self._exc = exc

    def capture(self) -> object:
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        if self._outcome is not None:
            return self._outcome
        return CapturedFrame(data=b"jpeg-bytes", mime_type="image/jpeg")


class FakeLocator:
    """Counts locate calls, records the frame, returns an injected outcome."""

    def __init__(self, outcome: object = None, exc: Exception | None = None) -> None:
        self.calls = 0
        self.frames: list[object] = []
        self._outcome = outcome
        self._exc = exc

    def locate(self, frame: object, target: str) -> object:
        self.calls += 1
        self.frames.append(frame)
        if self._exc is not None:
            raise self._exc
        if self._outcome is not None:
            return self._outcome
        return Point(x=120, y=240)


def _tool(
    capture: FakeCapture | None = None,
    locator: FakeLocator | None = None,
    notices: list[VisionNotice] | None = None,
) -> tuple[ScreenshotTool, FakeCapture, FakeLocator, list[VisionNotice]]:
    capture = capture or FakeCapture()
    locator = locator or FakeLocator()
    notices = notices if notices is not None else []
    return (
        ScreenshotTool(
            cast(FrameCapture, capture),
            cast(VisionLocator, locator),
            on_notice=notices.append,
        ),
        capture,
        locator,
        notices,
    )


# --------------------------------------------------------------------------
# Gate: pure decision over grounded-state + settings
# --------------------------------------------------------------------------


def test_default_settings_keep_vision_off():
    """The ticket's global default: vision is off until the user enables it."""
    assert SettingsValues().vision_toggle is False

    decision = decide_vision(_no_grounding(), _settings(), target="Save")

    assert isinstance(decision, Blocked)
    assert decision.reason is VisionBlockedReason.VISION_DISABLED


def test_canvas_app_message_is_the_ticket_one():
    decision = decide_vision(
        _no_grounding(),
        _settings(),
        target="canvas",
        app="figma",
        profile=_figma_profile(),
    )

    assert isinstance(decision, Blocked)
    assert decision.message == (
        "The app 'figma' is a canvas app and doesn't support accessibility. "
        "Please turn on vision for actions on it."
    )


def test_unknown_app_message_names_the_target_and_app():
    decision = decide_vision(
        _no_grounding(), _settings(), target="Save button", app="someapp"
    )

    assert isinstance(decision, Blocked)
    assert decision.message == (
        "Thera couldn't ground 'Save button' in 'someapp'. "
        "Please turn on vision for actions on it."
    )


def test_app_message_without_app_names_only_the_target():
    decision = decide_vision(_no_grounding(), _settings(), target="Save button")

    assert isinstance(decision, Blocked)
    assert decision.message == (
        "Thera couldn't ground 'Save button'. "
        "Please turn on vision for actions on it."
    )


def test_vision_is_allowed_only_after_no_grounding_and_when_enabled():
    decision = decide_vision(
        _no_grounding(), _settings(vision_toggle=True), target="Save"
    )

    assert isinstance(decision, Allowed)
    assert decision.target == "Save"


def test_grounded_result_blocks_vision_as_not_needed():
    decision = decide_vision(
        _grounded(), _settings(vision_toggle=True), target="Save"
    )

    assert _describe(decision) == VisionBlockedReason.NOT_NEEDED.value
    assert isinstance(decision, Blocked)
    assert "already found 'Save'" in decision.message


def test_missing_grounding_attempt_blocks_vision():
    """A bare screenshot request is not enough: the waterfall must miss first."""
    decision = decide_vision(None, _settings(vision_toggle=True), target="Save")

    assert _describe(decision) == (
        VisionBlockedReason.GROUNDING_NOT_ATTEMPTED.value
    )
    assert isinstance(decision, Blocked)
    assert "no_grounding" in decision.message


def test_tier1_is_forbidden_even_when_vision_is_enabled():
    """ADR-0005: Tier 1 has no screenshot tool, full stop."""
    decision = decide_vision(
        _no_grounding(),
        _settings(vision_toggle=True),
        target="Save",
        tier=ToolTier.TIER1,
    )

    assert _describe(decision) == VisionBlockedReason.TIER1_FORBIDDEN.value
    assert isinstance(decision, Blocked)
    assert "Tier-2-only" in decision.message


def test_popup_is_requested_for_a_disabled_canvas_app_by_default():
    decision = decide_vision(
        _no_grounding(),
        _settings(),
        target="canvas",
        app="figma",
        profile=_figma_profile(),
    )

    assert isinstance(decision, Blocked)
    assert decision.popup is True


def test_popup_toggle_off_suppresses_the_popup():
    decision = decide_vision(
        _no_grounding(),
        _settings(vision_needed_popup_toggle=False),
        target="canvas",
        app="figma",
        profile=_figma_profile(),
    )

    assert isinstance(decision, Blocked)
    assert decision.popup is False


def test_non_disabled_blocks_never_pop_up():
    decision = decide_vision(
        _grounded(), _settings(vision_toggle=True), target="Save"
    )

    assert isinstance(decision, Blocked)
    assert decision.popup is False


def test_wrong_settings_type_is_a_call_site_bug():
    wrong_settings = {"vision_toggle": True}
    with pytest.raises(ValueError):
        decide_vision(_no_grounding(), wrong_settings, target="Save")


# --------------------------------------------------------------------------
# Enabling vision: default-off toggle with cost disclosure
# --------------------------------------------------------------------------


def test_enable_vision_persists_and_discloses_the_cost(tmp_path):
    store = SettingsStore(
        tmp_path / "settings.json", profile_path=tmp_path / "pc_profile.json"
    )

    result = enable_vision(store)

    assert result.save.saved is True
    assert store.values.vision_toggle is True
    assert result.disclosure == VISION_COST_DISCLOSURE
    # A5: the latency figure is labelled as a design target, not measured here.
    assert "1–2 seconds" in result.disclosure
    assert "not measured" in result.disclosure


def test_enable_vision_reports_a_save_failure_without_raising(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()  # an unreadable path: loading degrades, saving refuses to clobber
    store = SettingsStore(path, profile_path=tmp_path / "pc_profile.json")

    result = enable_vision(store)

    assert result.save.saved is False
    assert result.save.reason is not None
    assert result.disclosure == VISION_COST_DISCLOSURE


def test_enable_vision_rejects_a_non_store():
    with pytest.raises(ValueError):
        enable_vision(object())


# --------------------------------------------------------------------------
# Screenshot tool: gated, injectable capture + locator
# --------------------------------------------------------------------------


def _screenshot_step(**args: object) -> Step:
    payload: dict[str, object] = {"target": "Save button"}
    payload.update(args)
    return Step("screenshot", payload)


def test_screenshot_tool_rejects_another_tool():
    tool, capture, _, _ = _tool()

    with pytest.raises(ValueError):
        tool.execute(
            Step("xdotool", {"action": "click"}),
            _no_grounding(),
            _settings(vision_toggle=True),
        )

    assert capture.calls == 0


def test_blocked_gate_never_captures_a_frame():
    tool, capture, locator, notices = _tool()

    outcome = tool.execute(_screenshot_step(), _no_grounding(), _settings())

    assert isinstance(outcome, VisionBlocked)
    assert outcome.decision.reason is VisionBlockedReason.VISION_DISABLED
    assert capture.calls == 0
    assert locator.calls == 0
    assert len(notices) == 1
    assert notices[0].active is False
    assert notices[0].reason == VisionBlockedReason.VISION_DISABLED.value
    assert notices[0].popup is True


def test_grounded_target_never_captures_a_frame():
    tool, capture, locator, notices = _tool()

    outcome = tool.execute(
        _screenshot_step(),
        _grounded(),
        _settings(vision_toggle=True),
    )

    assert isinstance(outcome, VisionBlocked)
    assert outcome.decision.reason is VisionBlockedReason.NOT_NEEDED
    assert capture.calls == 0
    assert locator.calls == 0
    assert notices[0].active is False


def test_capture_failure_is_a_labelled_degraded_result():
    """A failed capture claims nothing: no frame reaches the locator."""
    capture = FakeCapture(outcome=CaptureFailed(detail="no X display"))
    tool, _, locator, notices = _tool(capture=capture)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.CAPTURE_FAILED
    assert "no X display" in outcome.detail
    assert locator.calls == 0
    assert [notice.active for notice in notices] == [True, False]
    assert notices[-1].reason == VisionFailureReason.CAPTURE_FAILED.value


def test_capture_exception_degrades_instead_of_escaping():
    capture = FakeCapture(exc=RuntimeError("grim exploded"))
    tool, _, locator, _ = _tool(capture=capture)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.CAPTURE_FAILED
    assert "grim exploded" in outcome.detail
    assert locator.calls == 0


def test_empty_frame_never_reaches_the_locator():
    capture = FakeCapture(outcome=CapturedFrame(data=b""))
    tool, _, locator, _ = _tool(capture=capture)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.CAPTURE_FAILED
    assert locator.calls == 0


def test_locator_failure_is_a_labelled_degraded_result():
    locator = FakeLocator(outcome=LocateFailed(detail="target not visible"))
    tool, _, _, notices = _tool(locator=locator)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.NOT_LOCATED
    assert "target not visible" in outcome.detail
    assert [notice.active for notice in notices] == [True, False]
    assert notices[-1].reason == VisionFailureReason.NOT_LOCATED.value


def test_locator_exception_degrades_instead_of_escaping():
    locator = FakeLocator(exc=RuntimeError("model timeout"))
    tool, _, _, _ = _tool(locator=locator)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.NOT_LOCATED
    assert "model timeout" in outcome.detail


def test_impossible_locator_output_is_a_miss_not_a_fabricated_point():
    locator = FakeLocator(outcome=object())
    tool, _, _, _ = _tool(locator=locator)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.NOT_LOCATED


def test_successful_locate_returns_the_point_and_brackets_the_indicator():
    tool, capture, locator, notices = _tool()

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionLocated)
    assert outcome.point == Point(x=120, y=240)
    assert outcome.target == "Save button"
    assert capture.calls == 1
    assert locator.calls == 1
    assert isinstance(locator.frames[0], CapturedFrame)
    assert [notice.active for notice in notices] == [True, False]
    assert notices[0].target == "Save button"
    assert notices[-1].reason is None


def test_bad_target_is_a_labelled_degraded_result():
    tool, capture, locator, _ = _tool()

    outcome = tool.execute(
        Step("screenshot", {}), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.BAD_ARGS
    assert capture.calls == 0
    assert locator.calls == 0


def test_bad_app_argument_is_a_labelled_degraded_result():
    tool, capture, locator, _ = _tool()

    outcome = tool.execute(
        _screenshot_step(app=7),
        _no_grounding(),
        _settings(vision_toggle=True),
    )

    assert isinstance(outcome, VisionFailed)
    assert outcome.reason is VisionFailureReason.BAD_ARGS
    assert capture.calls == 0
    assert locator.calls == 0


def test_profile_app_is_used_when_the_step_omits_app():
    tool, _, _, notices = _tool()

    outcome = tool.execute(
        _screenshot_step(),
        _no_grounding(),
        _settings(),
        profile=_figma_profile(),
    )

    assert isinstance(outcome, VisionBlocked)
    assert outcome.decision.app == "figma"
    assert notices[0].app == "figma"
    assert notices[0].message == (
        "The app 'figma' is a canvas app and doesn't support accessibility. "
        "Please turn on vision for actions on it."
    )
    assert notices[0].popup is True


def test_a_raising_notice_sink_cannot_break_the_tool():
    """The HUD/chat sink is a transport; a dead one must not change the move."""
    calls: list[VisionNotice] = []

    def dead_sink(notice: VisionNotice) -> None:
        calls.append(notice)
        raise RuntimeError("stdout closed")

    tool = ScreenshotTool(FakeCapture(), FakeLocator(), on_notice=dead_sink)

    outcome = tool.execute(
        _screenshot_step(), _no_grounding(), _settings(vision_toggle=True)
    )

    assert isinstance(outcome, VisionLocated)
    assert len(calls) == 2


def test_the_tool_outcome_union_is_exhaustive():
    outcomes = [
        VisionLocated(
            target="Save",
            point=Point(x=1, y=2),
            frame=CapturedFrame(data=b"jpeg"),
        ),
        VisionBlocked(
            decision=Blocked(
                reason=VisionBlockedReason.VISION_DISABLED,
                message="off",
                target="Save",
            )
        ),
        VisionFailed(reason=VisionFailureReason.BAD_ARGS, detail="bad"),
    ]

    assert [_describe_outcome(outcome) for outcome in outcomes] == [
        "located",
        "blocked",
        "failed",
    ]


def test_screenshot_star_import_exposes_every_declared_name():
    """L-1: `__all__` used to list `notice_for`, which the module does not
    define — any `from thera.vision.screenshot import *` died with an
    AttributeError at import time. The declared surface must be real."""

    namespace: dict[str, Any] = {}
    exec("from thera.vision.screenshot import *", namespace)  # noqa: S102 - the star-import is exactly what is under test
    assert "notice_for" not in namespace
    assert "ScreenshotTool" in namespace


# --------------------------------------------------------------------------
# Chat record for the HUD indicator/popup
# --------------------------------------------------------------------------


def test_vision_record_round_trips_to_the_hud_wire():
    log = ChatLog()
    record = log.vision(
        active=False,
        reason="vision_disabled",
        message="Please turn on vision.",
        app="figma",
        popup=True,
        target="canvas",
    )

    assert isinstance(record, VisionRecord)
    assert record.kind is RecordKind.VISION
    wire = record_to_wire(record)
    assert wire["kind"] == "vision"
    assert wire["active"] is False
    assert wire["reason"] == "vision_disabled"
    assert wire["popup"] is True
    assert chat_frame(record) == {"chat": wire}


def test_notice_chat_fields_feed_the_chatlog():
    notice = VisionNotice(
        active=False,
        reason=VisionBlockedReason.VISION_DISABLED.value,
        message="Please turn on vision.",
        app="figma",
        popup=True,
        target="canvas",
    )
    log = ChatLog()

    record = log.vision(**notice.chat_fields())

    assert record.message == "Please turn on vision."
    assert record.app == "figma"
    assert record.popup is True


def test_tool_notices_can_be_wired_to_the_chat_stream():
    """The HUD path has no extra logic: notice → chat record → wire."""
    log = ChatLog()
    tool = ScreenshotTool(
        FakeCapture(),
        FakeLocator(),
        on_notice=lambda notice: log.vision(**notice.chat_fields()),
    )

    tool.execute(_screenshot_step(), _no_grounding(), _settings(vision_toggle=True))

    assert [record.kind for record in log.records] == [
        RecordKind.VISION,
        RecordKind.VISION,
    ]
    assert log.records[0].active is True
    assert log.records[1].active is False


def test_vision_record_rejects_a_non_boolean_active_flag():
    with pytest.raises(ValueError):
        VisionRecord(
            id="v",
            timestamp=1.0,
            active="yes",
            message="looking",
        )
