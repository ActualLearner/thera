"""The Grounding Resolver: turn a GUI target into screen coordinates without a
screenshot.

Ordering is capability-first (ADR-0006): when a `CapabilityProfile` for the
app is supplied, rungs the profile says are unavailable are skipped entirely.
Without a profile we walk the waterfall: DOM via CDP -> Chrome AX tree via CDP
-> AT-SPI2 -> EWMH.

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

import logging
from typing import Callable, assert_never

from thera.contracts import CapabilityProfile, GroundingMethod, GroundingResult
from thera.grounding.atspi import (
    AtspiAvailable,
    AtspiClient,
    AtspiError,
    AtspiHit,
    AtspiMiss,
    AtspiProbeError,
    AtspiUnavailable,
    describe_capability,
    describe_lookup,
)
from thera.grounding.cdp import CdpClient, CdpError
from thera.grounding.ewmh import (
    FrameGeometry,
    WmctrlClient,
    WmctrlError,
    frame_button_point,
    is_plausible_frame,
    is_plausible_point,
    is_plausible_window_geometry,
    match_frame_button,
)

logger = logging.getLogger(__name__)

#: Rungs in waterfall order, as `GroundingMethod` values.
_LADDER = (
    GroundingMethod.DOM,
    GroundingMethod.AX_TREE,
    GroundingMethod.AT_SPI2,
    GroundingMethod.EWMH,
)

#: The App-Capabilities read seam (ADR-0006 layer 2): a callable taking the app
#: name and returning that app's `CapabilityProfile`, or `None` when the
#: profile is unknown and the full waterfall must run. Ticket 4's
#: `CapabilityStore.get` and `CapabilityService.profile_for` both fit exactly.
CapabilitySource = Callable[..., "CapabilityProfile | None"]


class Resolver:
    """Capability-first grounding over DOM -> AX tree -> AT-SPI2 -> EWMH.

    Args:
        cdp: CDP client for the DOM and AX rungs. `None` disables both.
        wmctrl: EWMH client for the frame rung. `None` disables it.
        capabilities: optional App-Capabilities source (ADR-0006 layer 2) —
            typically ticket 4's `CapabilityStore.get` or
            `CapabilityService.profile_for`. Consulted when a caller says
            *which app* it is acting on (`resolve(app=...)`); a profile the
            source returns limits the rungs to the ones it leaves open, a
            `None` answer means "unknown, walk the full waterfall", and a
            source that raises *or returns a non-`CapabilityProfile` value* is
            degraded to `None` — dead/corrupt capability data claims nothing.
            An explicit `profile` argument to `resolve` always wins and skips
            the source.
        atspi: AT-SPI2 client for the native-a11y rung. `None` disables it.
            Its injectable capability probe decides whether the machine can
            serve the rung at all; a probe that is unavailable or fails skips
            the rung with a labelled log reason.

    Caching is deliberate and two-layered. The resolver itself caches
    **nothing**: every `resolve` call walks the rungs live, because a point
    resolved once is stale the moment the page moves. The only cache is the
    capability profile held by the store behind `capabilities`, whose
    lifetime is failure-driven with a 24h safety net (ADR-0006) — it caches a
    description of rungs, never a resolvable point.
    """

    def __init__(
        self,
        cdp: CdpClient | None = None,
        wmctrl: WmctrlClient | None = None,
        capabilities: CapabilitySource | None = None,
        atspi: AtspiClient | None = None,
    ) -> None:
        if capabilities is not None and not callable(capabilities):
            raise ValueError(
                "capabilities must be a callable taking the app name and "
                f"returning a CapabilityProfile or None, got {type(capabilities).__name__}"
            )
        self._cdp = cdp
        self._wmctrl = wmctrl
        self._capabilities = capabilities
        self._atspi = atspi

    def rung_order(self, profile: CapabilityProfile | None) -> tuple[GroundingMethod, ...]:
        """The rungs to try, in order, for `profile`.

        With no profile the full ladder runs: DOM -> AX tree -> AT-SPI2 ->
        EWMH. With a profile, rungs the profile marks unavailable are dropped:
        `has_dom=False` removes DOM, and `has_a11y=False` removes both the AX
        tree and AT-SPI2. AT-SPI2 is included only when the profile says the
        app has an accessibility tree **and** has no DOM (`has_a11y=True,
        has_dom=False`): a DOM-capable app is a browser/webview, which
        ADR-0006's chromium example grounds through DOM then AX and never
        through AT-SPI2. EWMH has no profile flag (it is window-manager state,
        always present on X11) and so always remains — including for canvas
        profiles, where ADR-0006's example skips rungs 1-4 but frame-button
        actions still apply (deliberate ticket-06 deviation; see the ADR
        addendum dated 2026-10-19).
        """
        if profile is None:
            return _LADDER
        order: list[GroundingMethod] = []
        if profile.has_dom:
            order.append(GroundingMethod.DOM)
        if profile.has_a11y:
            order.append(GroundingMethod.AX_TREE)
        if profile.has_a11y and not profile.has_dom:
            order.append(GroundingMethod.AT_SPI2)
        order.append(GroundingMethod.EWMH)
        return tuple(order)

    def resolve(
        self,
        target: str,
        window_hint: str | None = None,
        profile: CapabilityProfile | None = None,
        *,
        app: str | None = None,
    ) -> GroundingResult:
        """Locate `target`, returning `(x, y)` and the rung that found it.

        Args:
            target: natural-language description, e.g. `"Save button"` or
                `"minimize this window"`.
            window_hint: title substring of the app window to act on. It is
                forwarded to each CDP call under a private key for future
                scoping; the current transport ignores it for page selection
                (page choice happens in `discover_page_websocket_url`). The
                AT-SPI2 rung uses it to select the accessible frame, and the
                EWMH rung uses it to find the window.
            profile: optional `CapabilityProfile` constraining rungs. Always
                tried before `capabilities`; pass one when the caller already
                holds the profile.
            app: name of the app being acted on. When `profile` is `None` and
                `app` is given, the profile is looked up live through the
                capability source (if the resolver has one) — this is the
                capability-first path: an entry ruling out rungs skips them;
                a lookup miss or a failing source walks the full waterfall.

        Returns:
            `GroundingResult(found=True, x, y, method=...)` on success, or
            `GroundingResult(found=False)` when nothing locates the target —
            the caller routes that to the Vision Gate. No machine/data failure
            escapes this method: every rung failure degrades to a miss. An
            internal invariant violation (an unhandled tagged-union variant)
            still crashes loudly per B5.
        """
        if profile is None and self._capabilities is not None and app is not None:
            profile = self._profile_for(app)
        for method in self.rung_order(profile):
            if method is GroundingMethod.EWMH:
                result = self._try_ewmh(target, window_hint)
            elif method is GroundingMethod.AT_SPI2:
                result = self._try_atspi(target, window_hint)
            else:
                result = self._try_cdp(method, target, window_hint)
            if result is not None:
                return result
        return GroundingResult(found=False)

    def _profile_for(self, app: str) -> CapabilityProfile | None:
        """Ask the capability source about `app`; degrade any failure to None.

        A source that raises, or that returns anything other than a
        `CapabilityProfile`/`None` (e.g. a raw `dict` from a stale store),
        claims nothing: we return `None` so the full waterfall runs. This keeps
        the "no machine failure escapes `resolve`" contract.
        """
        # Only resolve()'s capability-first path calls this, and only after
        # checking `self._capabilities is not None` (B5: caller invariant,
        # asserted here so the optional source narrows).
        capabilities = self._capabilities
        assert capabilities is not None
        try:
            result = capabilities(app)
        except Exception:  # noqa: BLE001 - corrupt capability data claims nothing
            return None
        if result is None or isinstance(result, CapabilityProfile):
            return result
        return None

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

    def _try_atspi(self, target: str, window_hint: str | None) -> GroundingResult | None:
        """Try the AT-SPI2 rung, gated by the injected capability probe.

        The probe is the machine-level check (bindings + a11y bus); the profile
        already decided whether the *app* warrants this rung. An unavailable or
        failing probe skips the rung with a labelled reason, and a failed tree
        read degrades to a miss — neither reaches the caller as an exception.
        """
        client = self._atspi
        if client is None:
            return None

        capability = client.capability()
        match capability:
            case AtspiAvailable():
                pass
            case AtspiUnavailable():
                logger.info("AT-SPI2 rung skipped: %s", describe_capability(capability))
                return None
            case AtspiProbeError():
                logger.warning(
                    "AT-SPI2 rung skipped: %s", describe_capability(capability)
                )
                return None
            case _:
                assert_never(capability)

        lookup = client.find_element(target, window_hint)
        match lookup:
            case AtspiHit(x=x, y=y):
                return GroundingResult(
                    found=True, x=x, y=y, method=GroundingMethod.AT_SPI2
                )
            case AtspiMiss():
                return None
            case AtspiError():
                logger.info("AT-SPI2 rung miss: %s", describe_lookup(lookup))
                return None
            case _:
                assert_never(lookup)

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

        # Corrupt geometry claims nothing (H2/F3): reuse the parser's own
        # plausibility bounds so the guard holds even when a custom/degraded
        # client bypasses `parse_wmctrl_list`. A zero/negative size cannot be a
        # window, a frame with no titlebar (`top <= 0`) has no titlebar button to
        # locate, and an out-of-range computed point is not something to click.
        # A *negative* point inside the X11 range is left/above multi-monitor
        # geometry and is kept (F2).
        if not is_plausible_window_geometry(
            window.x, window.y, window.width, window.height
        ):
            return None
        if not is_plausible_frame(extents):
            return None
        if extents.top <= 0:
            return None

        x, y = frame_button_point(window, extents, button)
        if not is_plausible_point(x, y):
            return None
        return GroundingResult(found=True, x=x, y=y, method=GroundingMethod.EWMH)


def build_default_resolver(
    port: int = 9222,
    capabilities: CapabilitySource | None = None,
    atspi: AtspiClient | None = None,
) -> Resolver:
    """Construct a resolver wired to a real Chrome, `wmctrl`, and AT-SPI2.

    Kept as an explicit factory so importing this module (and constructing a
    test resolver) never touches the network or spawns a process.

    `capabilities` is the App-Capabilities source consulted on
    `resolve(app=...)`; see `Resolver` for its contract. `atspi` overrides the
    real AT-SPI2 client (the default is `PyatspiAccess` plus the read-only
    `probe_pyatspi` capability check; both do no I/O at construction).
    """
    from thera.grounding.atspi import PyatspiAccess, probe_pyatspi
    from thera.grounding.cdp import WebSocketTransport, discover_page_websocket_url

    try:
        ws_url = discover_page_websocket_url(port=port)
        cdp = CdpClient(WebSocketTransport(ws_url))
    except CdpError as exc:
        # No browser (or no `websocket-client`) right now; the DOM + AX rungs
        # are disabled and the resolver degrades to the native rungs. Never
        # silent: the reason is logged so a missing dependency is diagnosable.
        logger.warning(
            "DOM+AX grounding rungs disabled (%s); continuing with AT-SPI2/EWMH",
            exc,
        )
        cdp = None
    atspi_client = atspi if atspi is not None else AtspiClient(
        PyatspiAccess(), probe=probe_pyatspi
    )
    return Resolver(
        cdp=cdp,
        wmctrl=WmctrlClient(),
        capabilities=capabilities,
        atspi=atspi_client,
    )


__all__ = ["CapabilitySource", "Resolver", "build_default_resolver"]
