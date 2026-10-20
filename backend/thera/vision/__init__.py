"""Vision Gate + Tier-2 screenshot tool (ticket 14, ADR-0005/0006).

The public seams are re-exported here so callers (a future Tier-2 controller,
the HUD/chat wiring) depend on the package, not on module layout.
"""

from thera.vision.gate import (
    VISION_COST_DISCLOSURE,
    Allowed,
    Blocked,
    ToolTier,
    VisionBlockedReason,
    VisionEnableResult,
    VisionGateDecision,
    decide_vision,
    enable_vision,
)
from thera.vision.notice import VisionNotice
from thera.vision.screenshot import (
    CaptureFailed,
    CapturedFrame,
    FrameCapture,
    LocateFailed,
    Point,
    ScreenshotTool,
    VisionBlocked,
    VisionFailed,
    VisionFailureReason,
    VisionLocated,
    VisionLocator,
    VisionOutcome,
)

__all__ = [
    "VISION_COST_DISCLOSURE",
    "Allowed",
    "Blocked",
    "CaptureFailed",
    "CapturedFrame",
    "FrameCapture",
    "LocateFailed",
    "Point",
    "ScreenshotTool",
    "ToolTier",
    "VisionBlocked",
    "VisionBlockedReason",
    "VisionEnableResult",
    "VisionFailed",
    "VisionFailureReason",
    "VisionGateDecision",
    "VisionLocated",
    "VisionLocator",
    "VisionNotice",
    "VisionOutcome",
    "decide_vision",
    "enable_vision",
]
