"""The Grounding Resolver: turn a GUI target into screen coordinates without a
screenshot.

Ordering is capability-first (ADR-0006): when a `CapabilityProfile` for the
app is supplied, rungs the profile says are unavailable are skipped entirely.
Without a profile we walk the waterfall: DOM via CDP -> Chrome AX tree via CDP
-> EWMH.

Vision is deliberately *not* here (ADR-0005): the resolver's job is the fast
path, and the Tier-2 `screenshot` tool is a separate ticket. A total miss is
reported as `GroundingResult(found=False, method=None)` so the caller can route
to the Vision Gate.

Every rung is fault-tolerant: a rung that cannot run (no Chrome, no wmctrl, no
X display) is treated as a miss and the next rung is tried. If every rung is
unavailable, `resolve` returns `found=False` rather than raising — the caller
must not have to catch transport errors.
"""

from __future__ import annotations

from thera.contracts import CapabilityProfile, GroundingMethod, GroundingResult
from thera.grounding.cdp import CdpClient, CdpError
from thera.grounding.ewmh import (
    FrameGeometry,
    WmctrlClient,
    WmctrlError,
    frame_button_point,
    match_frame_button,
)

#: Rungs in waterfall order, as `GroundingMethod` values.
_LADDER = (GroundingMethod.DOM, GroundingMethod.AX_TREE, GroundingMethod.EWMH)


class Resolver:
    """Capability-first grounding over DOM -> AX tree -> EWMH.

    Args:
        cdp: CDP client for the DOM and AX rungs. `None` disables both.
        wmctrl: EWMH client for the frame rung. `None` disables it.
    """

    def __init__(self, cdp: CdpClient | None = None, wmctrl: WmctrlClient | None = None) -> None:
        self._cdp = cdp
        self._wmctrl = wmctrl

    def rung_order(self, profile: CapabilityProfile | None) -> tuple[GroundingMethod, ...]:
        """The rungs to try, in order, for `profile`.

        With no profile the full ladder runs. With a profile, rungs the profile
        marks unavailable are dropped: `has_dom=False` removes DOM, and
        `has_a11y=False` removes the AX tree. EWMH has no profile flag (it is
        window-manager state, always present on X11) and so always remains.
        """
        if profile is None:
            return _LADDER
        order: list[GroundingMethod] = []
        if profile.has_dom:
            order.append(GroundingMethod.DOM)
        if profile.has_a11y:
            order.append(GroundingMethod.AX_TREE)
        order.append(GroundingMethod.EWMH)
        return tuple(order)

    def resolve(
        self,
        target: str,
        window_hint: str | None = None,
        profile: CapabilityProfile | None = None,
    ) -> GroundingResult:
        """Locate `target`, returning `(x, y)` and the rung that found it.

        Args:
            target: natural-language description, e.g. `"Save button"` or
                `"minimize this window"`.
            window_hint: title substring of the app window to act on. Used to
                select the CDP page and to find the EWMH window.
            profile: optional `CapabilityProfile` (ADR-0006) constraining rungs.

        Returns:
            `GroundingResult(found=True, x, y, method=...)` on success, or
            `GroundingResult(found=False)` when nothing locates the target.
        """
        for method in self.rung_order(profile):
            if method is GroundingMethod.EWMH:
                result = self._try_ewmh(target, window_hint)
            else:
                result = self._try_cdp(method, target, window_hint)
            if result is not None:
                return result
        return GroundingResult(found=False)

    # -- rungs ------------------------------------------------------------

    def _try_cdp(
        self, method: GroundingMethod, target: str, window_hint: str | None
    ) -> GroundingResult | None:
        if self._cdp is None:
            return None
        try:
            if method is GroundingMethod.DOM:
                point = self._cdp.find_element(target, window_hint)
            else:
                point = self._cdp.find_in_ax_tree(target, window_hint)
        except CdpError:
            # No browser / protocol failure: treat as a miss and move on.
            return None
        if point is None:
            return None
        # Map the client's string method onto the contract enum.
        grounding_method = (
            GroundingMethod.DOM if point.method == "dom" else GroundingMethod.AX_TREE
        )
        return GroundingResult(found=True, x=point.x, y=point.y, method=grounding_method)

    def _try_ewmh(self, target: str, window_hint: str | None) -> GroundingResult | None:
        if self._wmctrl is None or not window_hint:
            return None

        button = match_frame_button(target)
        if button is None:
            # EWMH can only ground window-management targets (frame buttons).
            return None

        try:
            window = self._wmctrl.find_window(window_hint)
            if window is None:
                return None
            extents = self._wmctrl.frame_extents(window)
        except WmctrlError:
            return None

        x, y = frame_button_point(window, extents, button)
        return GroundingResult(found=True, x=x, y=y, method=GroundingMethod.EWMH)


def build_default_resolver(port: int = 9222) -> Resolver:
    """Construct a resolver wired to a real Chrome and a real `wmctrl`.

    Kept as an explicit factory so importing this module (and constructing a
    test resolver) never touches the network or spawns a process.
    """
    from thera.grounding.cdp import WebSocketTransport, discover_page_websocket_url

    try:
        ws_url = discover_page_websocket_url(port=port)
        cdp = CdpClient(WebSocketTransport(ws_url))
    except CdpError:
        # No browser right now; the resolver will degrade to EWMH.
        cdp = None
    return Resolver(cdp=cdp, wmctrl=WmctrlClient())


__all__ = ["Resolver", "build_default_resolver"]
