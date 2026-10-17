"""Capability probe — the cheap query that fills a CapabilityProfile.

ADR-0006 says the resolver should not guess in advance what an app supports; it
should *ask empirically*, cheaply, and cache the answer. This module is that
ask. It answers three questions about a running app:

``has_dom``
    Is this a browser/Electron with a reachable CDP debugging port? One
    ``Runtime.evaluate`` selector call decides it, and the answer also means the
    app is a webview, so the entry is session-keyed.
``has_a11y``
    Does an AT-SPI2 tree exist for this process?
``is_canvas``
    Does the app draw to an unbuffered surface? A canvas app with no DOM and no
    a11y is the case the Vision Gate exists for.

Cost discipline is the design constraint. The rungs are ordered cheapest-and-
most-decisive first and short-circuit where the answer is *decisive*:

* DOM reachable -> ``has_dom`` decided; canvas is never probed (a webview
  cannot be a canvas app).
* no DOM + canvas -> canvas decided (and keying); the AT-SPI2 rung is still
  asked, because the vision gate is canvas + no DOM + **no a11y** and a
  canvas app can expose an accessible tree.

Every backend is an injectable callable. The defaults try the real thing and
**fail soft**: no browser, no a11y bus, no X11 means ``False`` plus a recorded
reason, never an exception. A probe callable is allowed to raise; it is caught
and recorded.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

from thera.contracts import CapabilityProfile

#: Ports a Chromium-family browser exposes CDP on when launched with
#: ``--remote-debugging-port``. 9222 is the conventional default; the rest are
#: the ranges Thera's launcher uses. Probing is a TCP connect, which is cheap
#: and cannot hang on a closed port.
DEFAULT_CDP_PORTS: tuple[int, ...] = (9222, 9223, 9224)

#: A TCP connect to a loopback debug port should be immediate; anything longer
#: means the port is not ours to talk to.
_CDP_CONNECT_TIMEOUT = 0.05

CdpReachable = Callable[[str], bool]
DomSelector = Callable[[str], bool]
A11yAvailable = Callable[[str], bool]
CanvasProbe = Callable[[str], bool]
CliLookup = Callable[[str], bool | None]


@dataclass(frozen=True)
class ProbeResult:
    """The probed profile plus why each rung answered the way it did."""

    profile: CapabilityProfile
    reasons: tuple[str, ...] = ()

    @property
    def vision_required(self) -> bool:
        """True when the only rung left is vision (ADR-0006's vision gate).

        A canvas app with neither DOM nor a11y cannot be grounded without a
        screenshot, so Tier 1 must stop and ask for the gate to be opened.
        """
        p = self.profile
        return p.is_canvas and not p.has_dom and not p.has_a11y


class CapabilityProbe:
    """Probes a running app and returns a :class:`ProbeResult`.

    All backend callables take the app name and return ``bool`` (``cli_lookup``
    returns ``bool | None``). Injecting them is the test seam; the defaults
    below talk to the real machine and are used in production.
    """

    def __init__(
        self,
        *,
        cdp_reachable: CdpReachable | None = None,
        dom_selector_ok: DomSelector | None = None,
        a11y_available: A11yAvailable | None = None,
        canvas_probe: CanvasProbe | None = None,
        cli_lookup: CliLookup | None = None,
        known_binaries: Iterable[str] | None = None,
        ports: Sequence[int] = DEFAULT_CDP_PORTS,
    ) -> None:
        self._ports = tuple(ports)
        self._cdp_reachable = cdp_reachable or self._default_cdp_reachable
        self._dom_selector_ok = dom_selector_ok or self._default_dom_selector_ok
        self._a11y_available = a11y_available or self._default_a11y_available
        self._canvas_probe = canvas_probe or self._default_canvas_probe
        self._cli_lookup = cli_lookup
        # App names casefold everywhere in this layer (CapabilityStore,
        # PcProfile.find_app), and this snapshot is authoritative — a case
        # mismatch must not persist a false "no CLI".
        self._known_binaries = (
            {b.casefold() for b in known_binaries} if known_binaries is not None else None
        )

    # -- the probe ---------------------------------------------------------

    def probe(self, app: str, *, keyed_by: str | None = None) -> ProbeResult:
        """Probe ``app`` and return its capability profile.

        ``keyed_by`` overrides the DOM-based heuristic when the caller already
        knows how the app is built (e.g. a known-stable Electron app keyed by
        version). Otherwise a reachable DOM implies ``session`` keying.
        """
        reasons: list[str] = []

        has_cli = self._safe_cli(app, reasons)

        # Rung 1: is there a DOM to query? One selector call, at most.
        has_dom = False
        if self._safe_bool(self._cdp_reachable, app, "cdp", reasons):
            has_dom = self._safe_bool(self._dom_selector_ok, app, "dom", reasons)
            if not has_dom:
                reasons.append("cdp reachable but no element matched a selector")
        else:
            reasons.append("no reachable CDP debug port")

        if has_dom:
            # A live DOM is decisive about *keying* and canvas: the app is a
            # webview, so it cannot be a canvas app — but it does NOT decide
            # a11y, so that rung is still asked rather than fabricated.
            effective_keying = keyed_by or "session"
            has_a11y = self._safe_bool(self._a11y_available, app, "a11y", reasons)
            return self._finish(
                app,
                has_cli=has_cli,
                has_dom=True,
                has_a11y=has_a11y,
                is_canvas=False,
                keyed_by=effective_keying,
                reasons=reasons,
            )

        # Rung 2: cheap canvas query. Canvas, with no DOM above, also decides
        # the *keying* — but the a11y rung is still asked, because the vision
        # gate is canvas + no DOM + no a11y, and a canvas app can expose an
        # AT-SPI2 tree that would wrongly gate it behind vision if guessed.
        is_canvas = self._safe_bool(self._canvas_probe, app, "canvas", reasons)
        if is_canvas:
            reasons.append("draws to an unbuffered surface; no DOM to query")
            has_a11y = self._safe_bool(self._a11y_available, app, "a11y", reasons)
            return self._finish(
                app,
                has_cli=has_cli,
                has_dom=False,
                has_a11y=has_a11y,
                is_canvas=True,
                keyed_by=keyed_by or "version",
                reasons=reasons,
            )

        # Rung 3: AT-SPI2 presence.
        has_a11y = self._safe_bool(self._a11y_available, app, "a11y", reasons)
        if not has_a11y and not any("a11y" in r or "at-spi" in r for r in reasons):
            reasons.append("no AT-SPI2 tree for this app")

        return self._finish(
            app,
            has_cli=has_cli,
            has_dom=False,
            has_a11y=has_a11y,
            is_canvas=False,
            keyed_by=keyed_by or "version",
            reasons=reasons,
        )

    # -- helpers -----------------------------------------------------------

    def _finish(
        self,
        app: str,
        *,
        has_cli: bool | None,
        has_dom: bool,
        has_a11y: bool,
        is_canvas: bool,
        keyed_by: str,
        reasons: list[str],
    ) -> ProbeResult:
        keying = keyed_by if keyed_by in ("version", "session") else "version"
        profile = CapabilityProfile(
            app=app,
            has_cli=has_cli,
            has_dom=has_dom,
            has_a11y=has_a11y,
            is_canvas=is_canvas,
            keyed_by=keying,  # type: ignore[arg-type]
        )
        return ProbeResult(profile=profile, reasons=tuple(reasons))

    def _safe_bool(
        self,
        backend: Callable[[str], bool],
        app: str,
        label: str,
        reasons: list[str],
    ) -> bool:
        try:
            return bool(backend(app))
        except Exception as exc:  # noqa: BLE001 - degrade, never crash the probe
            reasons.append(f"{label} probe unavailable: {exc}")
            return False

    def _safe_cli(self, app: str, reasons: list[str]) -> bool | None:
        """CLI capability from the best available authority.

        ``known_binaries`` (e.g. ``PcProfile.path_binaries``) is an
        authoritative snapshot when supplied: presence and absence are both
        definitive answers, so it decides — ``None`` never leaves it here.
        Matching casefolds, like every other app-name lookup in this layer.
        ``cli_lookup`` is only consulted when no snapshot was given, and it
        alone may return ``None`` (unknown).
        """
        if self._known_binaries is not None:
            return app.casefold() in self._known_binaries
        if self._cli_lookup is None:
            return None
        try:
            return self._cli_lookup(app)
        except Exception as exc:  # noqa: BLE001
            reasons.append(f"cli lookup unavailable: {exc}")
            return None

    # -- default (real-machine) backends -----------------------------------

    def _default_cdp_reachable(self, app: str) -> bool:
        """True if a loopback CDP port accepts a connection."""
        for port in self._ports:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(_CDP_CONNECT_TIMEOUT)
                try:
                    if sock.connect_ex(("127.0.0.1", port)) == 0:
                        return True
                except OSError:
                    continue
        return False

    def _default_dom_selector_ok(self, app: str) -> bool:
        """A single selector call would go here once the CDP client is wired.

        Until the grounding ticket's client is available at this seam, the
        probe reports "no usable DOM" rather than fabricating one. This keeps
        the capability honest: an app is only marked DOM-capable when a real
        query succeeded.
        """
        return False

    def _default_a11y_available(self, app: str) -> bool:
        """Conservative default: no app-specific AT-SPI2 tree query yet.

        An env-var bus check cannot tell whether *this* process has an
        accessible tree — that would be a false positive for every app on the
        machine. The real query arrives with the grounding ticket (ADR-0006
        rung 3 wiring); until then the honest answer is ``False`` and the
        resolver falls through to its waterfall.
        """
        return False

    def _default_canvas_probe(self, app: str) -> bool:
        """Cheap canvas query.

        The real check reads the window's visual class from the X server
        (unbuffered/direct surface). Without an X connection bound here it
        answers ``False`` — the conservative answer, since marking a normal app
        as canvas would wrongly gate it behind vision.
        """
        return False


def probe_capabilities(
    app: str,
    *,
    cdp_reachable: CdpReachable | None = None,
    dom_selector_ok: DomSelector | None = None,
    a11y_available: A11yAvailable | None = None,
    canvas_probe: CanvasProbe | None = None,
    cli_lookup: CliLookup | None = None,
    known_binaries: Iterable[str] | None = None,
    keyed_by: str | None = None,
    ports: Sequence[int] = DEFAULT_CDP_PORTS,
) -> ProbeResult:
    """One-shot convenience wrapper around :class:`CapabilityProbe`."""
    probe = CapabilityProbe(
        cdp_reachable=cdp_reachable,
        dom_selector_ok=dom_selector_ok,
        a11y_available=a11y_available,
        canvas_probe=canvas_probe,
        cli_lookup=cli_lookup,
        known_binaries=known_binaries,
        ports=ports,
    )
    return probe.probe(app, keyed_by=keyed_by)
