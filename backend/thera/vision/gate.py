"""The Vision Gate: the one decision that lets a screenshot happen (ticket 14).

ADR-0005 makes vision the absolute last grounding rung and Tier-2-only;
ADR-0006 adds the global toggle (default off) and the honest one-line message
when the toggle is off but vision is needed. This module is the pure decision
over the two facts that are allowed to influence it:

* the **grounded state** — the waterfall must have declared ``no_grounding``
  (``GroundingResult(found=False)``) before a capture is even considered, and
* the **settings values** — ``vision_toggle`` and
  ``vision_needed_popup_toggle``.

No I/O, no clock, no capture happens here. :class:`~thera.vision.screenshot.
ScreenshotTool` consumes the decision; the HUD consumes the notice derived from
it. Keeping the gate pure is what makes the "vision is off" path testable
without a display.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Callable, cast

from thera.contracts import CapabilityProfile, GroundingResult
from thera.settings import SaveResult, SettingsValues

#: A5: labelled design target, not a measurement from this repo.
VISION_COST_DISCLOSURE = (
    "Vision is the slow, data-heavy last resort: ADR-0005's design target is "
    "about 1–2 seconds per click (not measured in this repo yet), and each "
    "capture sends an image of the active window to the vision model. Turn it "
    "on only for apps the fast grounding paths cannot reach."
)


class ToolTier(str, Enum):
    """Which tier is asking for a screenshot (ADR-0005)."""

    TIER1 = "tier1"
    TIER2 = "tier2"


class VisionBlockedReason(str, Enum):
    """Why a screenshot request was refused. Structured, never prose-only."""

    VISION_DISABLED = "vision_disabled"
    NOT_NEEDED = "not_needed"
    GROUNDING_NOT_ATTEMPTED = "grounding_not_attempted"
    TIER1_FORBIDDEN = "tier1_forbidden"


@dataclass(frozen=True)
class Allowed:
    """Vision may run: the waterfall missed, the toggle is on, and this is Tier 2."""

    target: str
    app: str | None = None


@dataclass(frozen=True)
class Blocked:
    """Vision may not run. ``message`` is the honest user-facing line."""

    reason: VisionBlockedReason
    message: str
    target: str
    app: str | None = None
    #: True only when the settings surface opted into Vision-Needed popups.
    popup: bool = False


VisionGateDecision = Allowed | Blocked


@dataclass(frozen=True)
class VisionEnableResult:
    """Outcome of enabling vision, plus the cost disclosure shown with it."""

    save: SaveResult
    disclosure: str = VISION_COST_DISCLOSURE


def decide_vision(
    grounding: GroundingResult | None,
    settings: SettingsValues,
    *,
    target: str,
    tier: ToolTier = ToolTier.TIER2,
    app: str | None = None,
    profile: CapabilityProfile | None = None,
) -> VisionGateDecision:
    """Decide whether a screenshot request may proceed.

    Args:
        grounding: The resolver's result for this target. ``None`` means no
            attempt is recorded (refused); ``found=False`` is the
            ``no_grounding`` declaration that unlocks vision; ``found=True``
            means the fast path already worked.
        settings: The typed settings values. Only ``vision_toggle`` and
            ``vision_needed_popup_toggle`` are consulted.
        target: The natural-language target, used in honest messages.
        tier: The requesting tier. Anything but ``TIER2`` is refused before
            any other consideration (ADR-0005).
        app: The app being acted on, when known.
        profile: The app's capability profile, when known. A canvas app with no
            accessibility tree gets the ticket's exact message.

    Returns:
        :class:`Allowed` or :class:`Blocked`. The union is closed; consumers
        ``match`` it exhaustively (B3).
    """
    if not isinstance(settings, SettingsValues):
        raise ValueError(
            "settings must be SettingsValues, "
            f"got {type(settings).__name__}"
        )
    if not isinstance(tier, ToolTier):
        raise ValueError(f"tier must be ToolTier, got {type(tier).__name__}")
    if profile is not None and not isinstance(profile, CapabilityProfile):
        raise ValueError(
            f"profile must be CapabilityProfile or None, got {type(profile).__name__}"
        )

    effective_app = app if app is not None else (
        profile.app if profile is not None else None
    )

    # A resolver that returns something other than a GroundingResult has not
    # declared anything; corrupt data claims nothing (A3), so vision stays
    # locked rather than guessing that a miss occurred.
    if grounding is not None and not isinstance(grounding, GroundingResult):
        grounding = None

    if tier is not ToolTier.TIER2:
        reason = VisionBlockedReason.TIER1_FORBIDDEN
        return Blocked(
            reason=reason,
            message=(
                "screenshot is Tier-2-only (ADR-0005); Tier 1 must report "
                "no_grounding instead of requesting vision."
            ),
            target=target,
            app=effective_app,
        )

    if grounding is None:
        reason = VisionBlockedReason.GROUNDING_NOT_ATTEMPTED
        return Blocked(
            reason=reason,
            message=(
                "Vision needs the grounding waterfall to report no_grounding "
                "before it can run."
            ),
            target=target,
            app=effective_app,
        )

    if grounding.found:
        reason = VisionBlockedReason.NOT_NEEDED
        return Blocked(
            reason=reason,
            message=f"Grounding already found '{target}'; vision is a last resort.",
            target=target,
            app=effective_app,
        )

    if not settings.vision_toggle:
        reason = VisionBlockedReason.VISION_DISABLED
        return Blocked(
            reason=reason,
            message=_disabled_message(target, effective_app, profile),
            target=target,
            app=effective_app,
            popup=settings.vision_needed_popup_toggle,
        )

    return Allowed(target=target, app=effective_app)


def enable_vision(store: object) -> VisionEnableResult:
    """Turn the global vision toggle on and return its cost disclosure.

    The settings surface must show ``disclosure`` at the moment of enabling
    (ADR-0006). The *real* :class:`SettingsStore` reports a persistence
    failure through ``save.saved=False`` (never raised); an arbitrary
    injected object may, conversely, raise from ``set`` — this function does
    not promise to degrade that, it only refuses a non-store argument.
    """
    if not callable(getattr(store, "set", None)):
        raise ValueError(
            "store must provide a callable set(field, value) method, "
            f"got {type(store).__name__}"
        )
    setter = cast(Callable[[str, bool], SaveResult], getattr(store, "set"))
    save = setter("vision_toggle", True)
    return VisionEnableResult(save=save)


def _disabled_message(
    target: str, app: str | None, profile: CapabilityProfile | None
) -> str:
    """ADR-0006's one-liner, specific about *why* vision is needed."""
    if profile is not None and profile.is_canvas and not profile.has_a11y:
        return (
            f"The app '{app or profile.app}' is a canvas app and doesn't "
            "support accessibility. Please turn on vision for actions on it."
        )
    if app is not None:
        return (
            f"Thera couldn't ground '{target}' in '{app}'. "
            "Please turn on vision for actions on it."
        )
    return (
        f"Thera couldn't ground '{target}'. "
        "Please turn on vision for actions on it."
    )


__all__ = [
    "VISION_COST_DISCLOSURE",
    "Allowed",
    "Blocked",
    "ToolTier",
    "VisionBlockedReason",
    "VisionEnableResult",
    "VisionGateDecision",
    "decide_vision",
    "enable_vision",
]
