"""User-visible Vision-Gate notices — the HUD's only input (ticket 14).

A notice is a *rendering record*, not a decision: the gate already decided and
the screenshot tool already produced an outcome. ``active`` is True while a
frame is being captured/grounded ("👁 Vision" in the HUD), False once the
attempt ends. ``reason`` is the structured degradation tag; ``message`` is the
honest line the user reads.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class VisionNotice:
    """One Vision-Gate state change for the HUD/chat surface."""

    active: bool
    message: str
    reason: str | None = None
    app: str | None = None
    #: Whether the HUD may raise a Vision-Needed popup for this notice.
    popup: bool = False
    target: str | None = None

    def chat_fields(self) -> dict[str, object]:
        """The keyword fields ``ChatLog.vision`` accepts.

        Keeps ``chatlog`` generic: the audit stream never imports this module.
        """
        return {
            "active": self.active,
            "message": self.message,
            "reason": self.reason,
            "app": self.app,
            "popup": self.popup,
            "target": self.target,
        }


__all__ = ["VisionNotice"]
