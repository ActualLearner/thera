"""The Tier-2 ``screenshot`` tool seam (ticket 14, ADR-0005/0006).

The tool is deliberately *not* wired into ``LinuxController`` yet: Tier 2 does
not exist in milestone 1, and the capture/locator seams are the thing that can
be verified hermetically. It performs the whole gated operation that the future
Tier-2 controller needs:

1. ask :func:`~thera.vision.gate.decide_vision` (pure) whether vision may run;
2. capture one frame through the injected ``capture`` seam;
3. ask the injected ``locator`` seam for a point inside that frame;
4. return a tagged outcome. The caller performs the eventual ``xdotool`` click
   — this module never fabricates one.

Every external failure (no display, empty frame, model timeout, a seam that
returns garbage) is an A3 degradation with a labelled reason and a notice; no
exception escapes ``execute`` for data/transport problems. Only call-site bugs
(the wrong tool, a non-``SettingsValues`` settings object) raise ``ValueError``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Protocol, assert_never

from thera.contracts import CapabilityProfile, GroundingResult, Step
from thera.settings import SettingsValues
from thera.vision.gate import (
    Allowed,
    Blocked,
    ToolTier,
    VisionGateDecision,
    decide_vision,
)
from thera.vision.notice import VisionNotice

logger = logging.getLogger(__name__)


class VisionFailureReason(str, Enum):
    """Structured reasons a *permitted* screenshot attempt did not produce a point."""

    BAD_ARGS = "bad_args"
    CAPTURE_FAILED = "vision_capture_failed"
    NOT_LOCATED = "vision_not_located"


@dataclass(frozen=True)
class CapturedFrame:
    """One captured frame. Bytes only — an empty frame is not a screenshot."""

    data: bytes
    mime_type: str = "image/jpeg"


@dataclass(frozen=True)
class CaptureFailed:
    """The capture seam could not produce a frame (A3: claims nothing)."""

    detail: str


CaptureOutcome = CapturedFrame | CaptureFailed


@dataclass(frozen=True)
class Point:
    """A screen point returned by the vision locator."""

    x: int
    y: int


@dataclass(frozen=True)
class LocateFailed:
    """The locator could not find the target in the frame."""

    detail: str


LocateOutcome = Point | LocateFailed


@dataclass(frozen=True)
class VisionLocated:
    """A permitted attempt found the target and still holds its frame."""

    target: str
    point: Point
    frame: CapturedFrame


@dataclass(frozen=True)
class VisionBlocked:
    """The gate refused the request; no frame was captured."""

    decision: Blocked


@dataclass(frozen=True)
class VisionFailed:
    """A permitted attempt degraded to a labelled failure."""

    reason: VisionFailureReason
    detail: str
    target: str | None = None


VisionOutcome = VisionLocated | VisionBlocked | VisionFailed


class FrameCapture(Protocol):
    """The screenshot backend seam (injectable; the real one needs a display)."""

    def capture(self) -> CaptureOutcome: ...


class VisionLocator(Protocol):
    """The multimodal-locator seam (injectable; tests never call a model)."""

    def locate(self, frame: CapturedFrame, target: str) -> LocateOutcome: ...


#: Where the tool reports its 👁 indicator/popup state. A dead transport is
#: swallowed exactly like the chat-log sink: it must not change the attempt.
NoticeSink = Callable[[VisionNotice], None]


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


class ScreenshotTool:
    """Gated capture + vision locate, with every seam injected.

    Args:
        capture: The frame-capture seam.
        locator: The visual locator seam.
        on_notice: Optional sink receiving ``VisionNotice``s (the HUD/chat
            wiring). Sink failures are logged, never propagated.
    """

    def __init__(
        self,
        capture: FrameCapture,
        locator: VisionLocator,
        *,
        on_notice: NoticeSink | None = None,
    ) -> None:
        if not callable(getattr(capture, "capture", None)):
            raise ValueError(
                "capture must provide a callable capture() method, "
                f"got {type(capture).__name__}"
            )
        if not callable(getattr(locator, "locate", None)):
            raise ValueError(
                "locator must provide a callable locate(frame, target) method, "
                f"got {type(locator).__name__}"
            )
        if on_notice is not None and not callable(on_notice):
            raise ValueError(
                f"on_notice must be callable, got {type(on_notice).__name__}"
            )
        self._capture = capture
        self._locator = locator
        self._on_notice = on_notice

    def execute(
        self,
        step: Step,
        grounding: GroundingResult | None,
        settings: SettingsValues,
        *,
        tier: ToolTier = ToolTier.TIER2,
        profile: CapabilityProfile | None = None,
    ) -> VisionOutcome:
        """Run the gated screenshot tool for one planner step.

        Raises:
            ValueError: ``step.tool`` is not ``"screenshot"``, ``settings`` is
                not a :class:`SettingsValues`, or ``tier``/``profile`` are not
                their typed values. Those are call-site bugs (A4/B5), not data.
        """
        if step.tool != "screenshot":
            raise ValueError(
                f"ScreenshotTool only executes the 'screenshot' tool, got {step.tool!r}"
            )
        if not isinstance(settings, SettingsValues):
            raise ValueError(
                f"settings must be SettingsValues, got {type(settings).__name__}"
            )
        if not isinstance(tier, ToolTier):
            raise ValueError(f"tier must be ToolTier, got {type(tier).__name__}")
        if profile is not None and not isinstance(profile, CapabilityProfile):
            raise ValueError(
                f"profile must be CapabilityProfile or None, got {type(profile).__name__}"
            )

        target = step.args.get("target")
        if not isinstance(target, str) or not target.strip():
            return self._fail(
                VisionFailureReason.BAD_ARGS,
                "screenshot requires a non-empty 'target' argument",
            )
        target = target.strip()

        app_arg = step.args.get("app")
        if app_arg is not None and (
            not isinstance(app_arg, str) or not app_arg.strip()
        ):
            return self._fail(
                VisionFailureReason.BAD_ARGS,
                "screenshot 'app' must be a non-empty string when given",
                target=target,
            )
        app = app_arg.strip() if isinstance(app_arg, str) else None

        decision = decide_vision(
            grounding,
            settings,
            target=target,
            tier=tier,
            app=app,
            profile=profile,
        )

        match decision:
            case Blocked() as blocked:
                self._notify(
                    VisionNotice(
                        active=False,
                        message=blocked.message,
                        reason=blocked.reason.value,
                        app=blocked.app,
                        popup=blocked.popup,
                        target=target,
                    )
                )
                return VisionBlocked(decision=blocked)
            case Allowed() as allowed:
                pass
            case _ as unreachable:  # pragma: no cover - exhaustiveness proof
                assert_never(unreachable)

        self._notify(
            VisionNotice(
                active=True,
                message=f"Vision is looking at the screen for '{allowed.target}'.",
                app=allowed.app,
                target=allowed.target,
            )
        )

        try:
            captured = self._capture.capture()
        except Exception as exc:  # no display / driver failure is data
            return self._fail(
                VisionFailureReason.CAPTURE_FAILED,
                f"screenshot capture failed: {exc}",
                target=target,
            )

        if isinstance(captured, CaptureFailed):
            return self._fail(
                VisionFailureReason.CAPTURE_FAILED,
                captured.detail,
                target=target,
            )

        if not isinstance(captured, CapturedFrame) or not captured.data:
            return self._fail(
                VisionFailureReason.CAPTURE_FAILED,
                "screenshot capture returned no usable frame",
                target=target,
            )

        try:
            located = self._locator.locate(captured, target)
        except Exception as exc:
            return self._fail(
                VisionFailureReason.NOT_LOCATED,
                f"vision locate failed: {exc}",
                target=target,
            )

        if isinstance(located, LocateFailed):
            return self._fail(
                VisionFailureReason.NOT_LOCATED,
                located.detail,
                target=target,
            )

        if (
            not isinstance(located, Point)
            or not _is_int(located.x)
            or not _is_int(located.y)
        ):
            return self._fail(
                VisionFailureReason.NOT_LOCATED,
                "vision locator did not return a point",
                target=target,
            )

        self._notify(
            VisionNotice(
                active=False,
                message=f"Vision located '{target}'.",
                app=allowed.app,
                target=target,
            )
        )
        return VisionLocated(target=target, point=located, frame=captured)

    # -- notices -----------------------------------------------------------

    def _fail(
        self,
        reason: VisionFailureReason,
        detail: str,
        *,
        target: str | None = None,
    ) -> VisionFailed:
        self._notify(
            VisionNotice(
                active=False,
                message=detail,
                reason=reason.value,
                target=target,
            )
        )
        return VisionFailed(reason=reason, detail=detail, target=target)

    def _notify(self, notice: VisionNotice) -> None:
        if self._on_notice is None:
            return
        try:
            self._on_notice(notice)
        except Exception as exc:  # dead HUD/stdout must not change the move
            logger.warning("vision: notice sink failed: %s", exc)


__all__ = [
    "CaptureFailed",
    "CapturedFrame",
    "CaptureOutcome",
    "FrameCapture",
    "LocateFailed",
    "LocateOutcome",
    "NoticeSink",
    "Point",
    "ScreenshotTool",
    "VisionBlocked",
    "VisionFailed",
    "VisionFailureReason",
    "VisionLocated",
    "VisionLocator",
    "VisionOutcome",
    "notice_for",
]
