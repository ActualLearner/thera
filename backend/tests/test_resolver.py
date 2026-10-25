"""The Resolver: capability-first ordering (ADR-0006) over the rungs
DOM -> AX tree -> EWMH, never falling back to vision (ADR-0005).

Everything here runs with a fake CDP transport and a fake wmctrl runner —
no browser and no X display required.
"""

from __future__ import annotations

import json
import logging

from thera.contracts import CapabilityProfile, GroundingMethod
from thera.grounding.cdp import CdpClient, CdpError, FakeCdpTransport
from thera.grounding.ewmh import WmctrlClient
from thera.grounding.resolver import Resolver


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

#: Marker carried by the viewport-metrics expression (see cdp.py); the fake
#: transport answers that Runtime.evaluate call separately.
METRICS_MARKER = "thera:viewport-metrics"


def _identity_metrics():
    """Viewport metrics that leave CSS pixels equal to screen pixels."""
    return json.dumps(
        {
            "result": {
                "type": "object",
                "value": {
                    "screenX": 0,
                    "screenY": 0,
                    "outerW": 800,
                    "outerH": 600,
                    "innerW": 800,
                    "innerH": 600,
                    "dpr": 1,
                },
            }
        }
    )


def _metrics(screenX=0, screenY=0, outerW=1000, outerH=800, innerW=900, innerH=700, dpr=1.5):
    return json.dumps(
        {
            "result": {
                "type": "object",
                "value": {
                    "screenX": screenX,
                    "screenY": screenY,
                    "outerW": outerW,
                    "outerH": outerH,
                    "innerW": innerW,
                    "innerH": innerH,
                    "dpr": dpr,
                },
            }
        }
    )


def _cdp(responses, *, metrics=None):
    return FakeCdpTransport(
        responses, evaluate={METRICS_MARKER: metrics or _identity_metrics()}
    )


def _rect(x, y, w, h):
    return json.dumps({"result": {"type": "object", "value": {"x": x, "y": y, "width": w, "height": h}}})


def _no_dom_element():
    return json.dumps({"result": {"type": "undefined"}})


def _ax_tree(entries):
    return json.dumps({"nodes": entries})


def _client(transport):
    return CdpClient(transport)


WMCTRL_TEXT = "Thera — Chromium — 800x600\n"


def _wmctrl_runner(argv):
    if argv[0] == "wmctrl":
        return "0x03a0000a  0 300   200  800  600  host Chromium\n"
    return "_NET_FRAME_EXTENTS(CARDINAL) = 1, 1, 28, 1\n"


def _wmctrl_client():
    return WmctrlClient(runner=_wmctrl_runner)


# --------------------------------------------------------------------------
# Protocol conformance
# --------------------------------------------------------------------------


def test_resolver_satisfies_grounding_resolver_protocol():
    # GroundingResolver is a structural Protocol and is not @runtime_checkable
    # (contracts.py is frozen), so we check conformance structurally: the
    # method exists and accepts the protocol's parameters.
    transport = FakeCdpTransport({})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    assert callable(getattr(resolver, "resolve", None))
    import inspect

    signature = inspect.signature(resolver.resolve)
    assert {"target", "window_hint"} <= set(signature.parameters)


# --------------------------------------------------------------------------
# DOM rung
# --------------------------------------------------------------------------


def test_dom_hit_returns_coords_and_method_dom():
    transport = _cdp({"Runtime.evaluate": _rect(100, 200, 80, 40)})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save")
    assert result.found
    assert (result.x, result.y) == (140, 220)
    assert result.method is GroundingMethod.DOM


def test_dom_hit_is_reported_in_screen_pixels_not_viewport_pixels():
    # Review H3/F1: the CDP rung reads viewport CSS px but must report device
    # (screen) px, scaling the whole CSS sum by dpr.
    # Independent derivation: css centre (30, 30), screenX/Y=100/50, chrome
    # 1000-900=100 and 800-700=100, dpr 1.5 ->
    # x=(100+100+30)*1.5=345, y=(50+100+30)*1.5=270. The pre-fix formula gave
    # (245, 195) and identity would give (30, 30).
    transport = _cdp(
        {"Runtime.evaluate": _rect(10, 20, 40, 20)},  # css centre (30, 30)
        metrics=_metrics(screenX=100, screenY=50, outerW=1000, outerH=800, innerW=900, innerH=700, dpr=1.5),
    )
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save")
    assert result.found
    assert (result.x, result.y) == (345, 270)
    assert (result.x, result.y) != (30, 30)


def test_window_hint_is_forwarded_and_ewmh_only_scoping_today():
    # Review L2: the hint is forwarded to CDP as a query param (a hook for
    # future page scoping); the current transport ignores it for page selection.
    # EWMH is where it actually selects the window.
    transport = _cdp({"Runtime.evaluate": _rect(1, 2, 3, 4)})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    resolver.resolve("Save", window_hint="Chromium")
    method, params = transport.calls[0]
    assert method == "Runtime.evaluate"
    assert "Chromium" in json.dumps(params)


# --------------------------------------------------------------------------
# Fall-through: DOM -> AX tree -> EWMH
# --------------------------------------------------------------------------


def test_dom_miss_falls_through_to_ax_tree():
    transport = _cdp(
        {
            "Runtime.evaluate": _no_dom_element(),
            "Accessibility.getFullAXTree": _ax_tree(
                [
                    {
                        "nodeId": "2",
                        "role": {"value": "button"},
                        "name": {"value": "Save"},
                        "backendDOMNodeId": 42,
                    }
                ]
            ),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save")
    assert result.found
    assert (result.x, result.y) == (50, 25)
    assert result.method is GroundingMethod.AX_TREE
    # The DOM rung really ran and really missed (one text-walk evaluate), and
    # the natural-language target never became a CSS selector (review M3).
    calls = [m for m, _ in transport.calls]
    assert "Runtime.evaluate" in calls
    assert "DOM.querySelector" not in calls


def test_protocol_error_on_dom_rung_still_falls_through_to_ax_tree():
    # A malformed DOM reply must not abort the whole resolve; the AX rung runs.
    transport = _cdp(
        {
            "Runtime.evaluate": "not json",
            "Accessibility.getFullAXTree": _ax_tree(
                [
                    {
                        "nodeId": "2",
                        "role": {"value": "button"},
                        "name": {"value": "Save"},
                        "backendDOMNodeId": 42,
                    }
                ]
            ),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save")
    assert result.found
    assert result.method is GroundingMethod.AX_TREE


def _clean_miss_transport(extra=None, *, metrics=None):
    """A transport where both CDP rungs miss cleanly."""
    responses = {
        "Runtime.evaluate": _no_dom_element(),
        "Accessibility.getFullAXTree": _ax_tree([]),
    }
    if extra:
        responses.update(extra)
    return FakeCdpTransport(
        responses, evaluate={METRICS_MARKER: metrics or _identity_metrics()}
    )


def test_dom_and_ax_miss_fall_through_to_ewmh():
    # A frame-button target: no DOM element and no AX node named "minimize",
    # but EWMH can compute it from the frame extents.
    resolver = Resolver(cdp=_client(_clean_miss_transport()), wmctrl=_wmctrl_client())
    result = resolver.resolve("minimize", window_hint="Chromium")
    assert result.found
    assert result.method is GroundingMethod.EWMH


def test_ewmh_frame_button_coords_are_computed_from_extents():
    resolver = Resolver(cdp=_client(_clean_miss_transport()), wmctrl=_wmctrl_client())
    result = resolver.resolve("close", window_hint="Chromium")
    assert result.found
    # Window client origin (300, 200), 800x600, extents right=1 top=28.
    # close x = 300 + 800 + 1 - gap(4) - size//2(8) = 1089
    # close y = 200 - 28//2 = 186
    assert (result.x, result.y) == (1089, 186)


def _negative_monitor_runner(argv):
    if argv[0] == "wmctrl":
        return "0x0b  0 -1920 -120 800 600 host Left Monitor\n"
    return "_NET_FRAME_EXTENTS(CARDINAL) = 1, 1, 28, 1\n"


def test_ewmh_grounds_a_left_of_primary_monitor_window_at_negative_coords():
    # Review F2: a monitor to the left/above the primary has a negative origin;
    # the computed point is legitimately negative and must be kept.
    resolver = Resolver(
        cdp=_client(_clean_miss_transport()),
        wmctrl=WmctrlClient(runner=_negative_monitor_runner),
    )
    result = resolver.resolve("close", window_hint="Left Monitor")
    assert result.found
    assert result.method is GroundingMethod.EWMH
    # close: frame_right = -1920 + 800 + 1 = -1119; centre_x = -1119 - 4 - 8 = -1131
    # centre_y = -120 - 28//2 = -134
    assert (result.x, result.y) == (-1131, -134)


class _StubWmctrl:
    """A degraded/injected client that bypasses `parse_wmctrl_list`."""

    def __init__(self, window, extents):
        self._window = window
        self._extents = extents

    def find_window(self, hint):
        return self._window

    def frame_extents(self, window):
        return self._extents


def test_injected_client_with_extreme_geometry_is_rejected():
    # Review F3: the resolver's guard reuses the parser's bounds, so an injected
    # client returning out-of-range geometry still cannot produce a point.
    from thera.grounding.ewmh import FrameGeometry, Window

    resolver = Resolver(
        cdp=_client(_clean_miss_transport()),
        wmctrl=_StubWmctrl(
            Window(window_id="0xffff", x=100000, y=0, width=800, height=600, title="Bogus"),
            FrameGeometry(left=1, right=1, top=28, bottom=1),
        ),
    )
    result = resolver.resolve("close", window_hint="Bogus")
    assert result.found is False
    assert result.method is None


def test_injected_client_with_absurd_frame_is_rejected():
    from thera.grounding.ewmh import FrameGeometry, Window

    resolver = Resolver(
        cdp=_client(_clean_miss_transport()),
        wmctrl=_StubWmctrl(
            Window(window_id="0x1", x=0, y=0, width=800, height=600, title="Bogus"),
            FrameGeometry(left=1, right=1, top=99999, bottom=1),
        ),
    )
    result = resolver.resolve("close", window_hint="Bogus")
    assert result.found is False
    assert result.method is None



def test_total_miss_returns_found_false_with_no_method_and_never_vision():
    resolver = Resolver(cdp=_client(_clean_miss_transport()), wmctrl=_wmctrl_client())
    result = resolver.resolve("Frobnicate the widget", window_hint="Chromium")
    assert result.found is False
    assert result.x is None and result.y is None
    assert result.method is None
    # Vision is another ticket's job; the resolver must never claim it.
    assert result.method != GroundingMethod.VISION


def test_total_miss_when_no_window_matches_the_hint():
    resolver = Resolver(cdp=_client(_clean_miss_transport()), wmctrl=_wmctrl_client())
    result = resolver.resolve("minimize", window_hint="Definitely Not Open")
    assert result.found is False
    assert result.method is None


# --------------------------------------------------------------------------
# Capability-first ordering (ADR-0006) — the important behaviour
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Capability source: the resolver looks up App Capabilities itself (ADR-0006)
# --------------------------------------------------------------------------


def _profile(*, has_dom, has_a11y):
    return CapabilityProfile(
        app="chromium",
        has_cli=None,
        has_dom=has_dom,
        has_a11y=has_a11y,
        is_canvas=not (has_dom or has_a11y),
        keyed_by="session",
    )


def test_profile_without_dom_skips_dom_rung_entirely():
    transport = _clean_miss_transport(
        {
            "Runtime.evaluate": _rect(1, 2, 3, 4),  # would hit if DOM were consulted
            "Accessibility.getFullAXTree": _ax_tree(
                [
                    {
                        "nodeId": "2",
                        "role": {"value": "button"},
                        "name": {"value": "Save"},
                        "backendDOMNodeId": 42,
                    }
                ]
            ),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save", window_hint="Chromium", profile=_profile(has_dom=False, has_a11y=True))
    assert result.found
    assert result.method is GroundingMethod.AX_TREE
    # The DOM query expression must never have been evaluated.
    evaluated = [
        json.dumps(params)
        for method, params in transport.calls
        if method == "Runtime.evaluate"
    ]
    assert not any("getBoundingClientRect" in e for e in evaluated), (
        "DOM rung was consulted despite profile.has_dom=False"
    )


def test_profile_without_dom_or_a11y_uses_ewmh_only():
    transport = _clean_miss_transport()
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("minimize", window_hint="Chromium", profile=_profile(has_dom=False, has_a11y=False))
    assert result.found
    assert result.method is GroundingMethod.EWMH
    assert not transport.calls, "no CDP rung should run when the profile disables both"


# --------------------------------------------------------------------------
# Failure handling — actionable errors, not stack traces
# --------------------------------------------------------------------------


def test_no_browser_running_still_tries_the_next_rung():
    # The CDP transport raises (no Chrome); the resolver must degrade to EWMH
    # rather than propagate the exception.
    class DeadTransport(FakeCdpTransport):
        def call(self, method, params):
            raise CdpError("cannot connect to CDP at 127.0.0.1:9222")

    transport = DeadTransport({})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("minimize", window_hint="Chromium")
    assert result.found
    assert result.method is GroundingMethod.EWMH


def test_nothing_available_returns_found_false_rather_than_raising():
    class DeadTransport(FakeCdpTransport):
        def call(self, method, params):
            raise CdpError("no browser")

    def dead_runner(argv):
        from thera.grounding.ewmh import WmctrlError

        raise WmctrlError("wmctrl unavailable")

    resolver = Resolver(cdp=_client(DeadTransport({})), wmctrl=WmctrlClient(runner=dead_runner))
    result = resolver.resolve("Save", window_hint="Chromium")
    assert result.found is False
    assert result.method is None


def test_malformed_cdp_replies_degrade_to_a_clean_miss():
    # Review M2: wrong-shaped DOM/AX replies are normalised to CdpError, which
    # the resolver already treats as a rung miss — resolve never raises.
    transport = _cdp(
        {
            "Runtime.evaluate": json.dumps([1, 2]),  # list, not an envelope
            "Accessibility.getFullAXTree": json.dumps([1, 2]),
        }
    )
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Frobnicate", window_hint="Chromium")
    assert result.found is False
    assert result.method is None


# --------------------------------------------------------------------------
# Vision is out of scope (ADR-0005)
# --------------------------------------------------------------------------


def test_grounding_package_never_references_vision():
    """The resolver's job is the fast path; vision belongs to another ticket.

    A source-level guard: prevent a future edit from quietly adding a vision
    fallback here. We look for the vision *enum member* and the `screenshot`
    tool as a string literal, not mentions in prose docstrings.
    """
    import thera.grounding as grounding_pkg

    from pathlib import Path

    for module in ("resolver.py", "cdp.py", "ewmh.py", "atspi.py"):
        source = (Path(grounding_pkg.__file__).parent / module).read_text()
        assert "GroundingMethod.VISION" not in source, f"{module} references vision"
        assert '"screenshot"' not in source, f"{module} references the screenshot tool"
        assert "'screenshot'" not in source, f"{module} references the screenshot tool"


# --------------------------------------------------------------------------
# Capability profile: canvas apps
# --------------------------------------------------------------------------


def test_canvas_profile_with_no_dom_or_a11y_falls_to_ewmh_only():
    # A canvas app has neither DOM nor a11y; EWMH still covers its frame
    # (deliberate ticket-06 deviation — see the ADR-0006 addendum).
    profile = CapabilityProfile(
        app="figma",
        has_cli=None,
        has_dom=False,
        has_a11y=False,
        is_canvas=True,
        keyed_by="session",
    )
    transport = _clean_miss_transport()
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("close", window_hint="Chromium", profile=profile)
    assert result.found
    assert result.method is GroundingMethod.EWMH
    assert not transport.calls


# --------------------------------------------------------------------------
# Capability source lookup (ADR-0006 layer 2 -> resolver wiring). The source
# is exactly ticket 4's CapabilityStore.get / CapabilityService.profile_for
# seam: a callable taking the app name and returning a profile or None.
# --------------------------------------------------------------------------


def test_capability_source_supplies_profile_and_skips_ruled_out_rungs():
    # A store hit for a DOM-less, a11y-capable app: the resolver consults the
    # source itself (no explicit profile argument) and skips the DOM rung even
    # though the page would have answered.
    transport = _clean_miss_transport(
        {
            "Runtime.evaluate": _rect(1, 2, 3, 4),  # would hit if DOM were consulted
            "Accessibility.getFullAXTree": _ax_tree(
                [
                    {
                        "nodeId": "2",
                        "role": {"value": "button"},
                        "name": {"value": "Save"},
                        "backendDOMNodeId": 42,
                    }
                ]
            ),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    source = {"chromium": _profile(has_dom=False, has_a11y=True)}
    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=source.get,
    )
    result = resolver.resolve("Save", window_hint="Chromium", app="chromium")
    assert result.found
    assert result.method is GroundingMethod.AX_TREE
    evaluated = [
        json.dumps(params)
        for method, params in transport.calls
        if method == "Runtime.evaluate"
    ]
    assert not any("getBoundingClientRect" in e for e in evaluated), (
        "DOM rung was consulted despite the capability source ruling it out"
    )


def test_capability_source_miss_runs_the_full_waterfall():
    # A cache miss is the ADR's trigger for the waterfall: the source answers
    # None and every rung runs.
    transport = _clean_miss_transport({"Runtime.evaluate": _rect(10, 20, 4, 4)})
    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=lambda app: None,
    )
    result = resolver.resolve("Save", window_hint="Chromium", app="unknown-app")
    assert result.found
    assert result.method is GroundingMethod.DOM
    calls = [m for m, _ in transport.calls]
    assert "Runtime.evaluate" in calls  # DOM rung ran


def test_capability_source_raising_degrades_to_waterfall():
    # A dead/corrupt capability source claims nothing: the resolver must not
    # propagate, and must ground anyway.
    transport = _clean_miss_transport({"Runtime.evaluate": _rect(10, 20, 4, 4)})

    def corrupt_store(app):
        raise ValueError("capabilities.json is unreadable")

    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=corrupt_store,
    )
    result = resolver.resolve("Save", window_hint="Chromium", app="chromium")
    assert result.found
    assert result.method is GroundingMethod.DOM


def test_capability_source_returning_a_dict_degrades_to_waterfall():
    # Review M1: a malformed (wrong-type) return must not reach `.has_dom` and
    # raise AttributeError out of resolve — it claims nothing and the waterfall
    # runs. The dict would have disabled the DOM rung if it were trusted.
    transport = _clean_miss_transport({"Runtime.evaluate": _rect(10, 20, 4, 4)})
    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=lambda app: {"has_dom": False, "has_a11y": False},
    )
    result = resolver.resolve("Save", window_hint="Chromium", app="chromium")
    assert result.found
    assert result.method is GroundingMethod.DOM


def test_capability_source_returning_junk_object_degrades_to_waterfall():
    transport = _clean_miss_transport({"Runtime.evaluate": _rect(10, 20, 4, 4)})
    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=lambda app: object(),
    )
    result = resolver.resolve("Save", window_hint="Chromium", app="chromium")
    assert result.found
    assert result.method is GroundingMethod.DOM


def test_explicit_profile_takes_precedence_and_source_is_not_consulted():
    transport = _clean_miss_transport()
    seen: list[str] = []

    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=_wmctrl_client(),
        capabilities=lambda app: seen.append(app) or _profile(has_dom=True, has_a11y=True),
    )
    profile = _profile(has_dom=False, has_a11y=False)
    resolver.resolve("minimize", window_hint="Chromium", profile=profile, app="chromium")
    assert seen == []  # the explicit profile won; the source never ran
    assert not transport.calls


def test_no_app_and_no_source_behaves_as_before():
    # The provider is optional; without app/source the plain waterfall is the
    # order. Everything misses in CDP, so both CDP rungs really walk: the DOM
    # expression first, the AX tree after — and EWMH finally finds the frame
    # button (result.method below).
    transport = _clean_miss_transport()
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("minimize", window_hint="Chromium")
    assert result.found
    assert result.method is GroundingMethod.EWMH
    calls = [m for m, _ in transport.calls]
    assert "Runtime.evaluate" in calls and "Accessibility.getFullAXTree" in calls
    # Waterfall order, not fan-out: the AX tree is consulted only after the
    # DOM rung has finished missing.
    assert (
        calls.index("Accessibility.getFullAXTree") > calls.index("Runtime.evaluate")
    ), f"AX tree reached before DOM completed: {calls}"


def test_first_hit_ends_the_walk_and_later_rungs_are_not_consulted():
    # A waterfall, not a fan-out: as soon as one rung locates the target the
    # resolve ends there. A DOM hit must not cost an AX-tree walk.
    transport = _clean_miss_transport({"Runtime.evaluate": _rect(10, 20, 4, 4)})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    result = resolver.resolve("Save", window_hint="Chromium")
    assert result.found
    assert result.method is GroundingMethod.DOM
    calls = [m for m, _ in transport.calls]
    assert "Accessibility.getFullAXTree" not in calls, (
        f"AX tree consulted after the DOM rung already found the target: {calls}"
    )


def test_ax_tree_hit_does_not_reach_ewmh():
    # Same rule one rung down: a clean AX hit ends the walk, so the EWMH rung
    # never talks to the window manager — pinned with a spy runner, not by
    # absence of a call.
    calls: list[list[str]] = []

    def spying_runner(argv):
        calls.append(argv)
        return _wmctrl_runner(argv)

    transport = _clean_miss_transport(
        {
            "Accessibility.getFullAXTree": _ax_tree(
                [
                    {
                        "nodeId": "2",
                        "role": {"value": "button"},
                        "name": {"value": "close"},
                        "backendDOMNodeId": 42,
                    }
                ]
            ),
            "DOM.getBoxModel": json.dumps({"model": {"content": [0, 0, 100, 0, 100, 50, 0, 50]}}),
        }
    )
    resolver = Resolver(
        cdp=_client(transport),
        wmctrl=WmctrlClient(runner=spying_runner),
    )
    result = resolver.resolve("close", window_hint="Chromium")
    assert result.found
    assert result.method is GroundingMethod.AX_TREE
    assert "Accessibility.getFullAXTree" in [m for m, _ in transport.calls]
    assert calls == [], "the EWMH rung ran after the AX tree had already found the target"


def test_non_callable_capability_source_is_a_constructor_error():
    import pytest

    with pytest.raises(ValueError):
        Resolver(capabilities=_profile(has_dom=True, has_a11y=True))  # not callable


def test_resolution_is_live_every_call_and_never_cached():
    # The ADR's rule as a contract: resolve on demand, every action. The same
    # resolver, same arguments, must reach the transport twice and return
    # whatever the live page is saying *now* — not the first answer.
    class LiveTransport(FakeCdpTransport):
        def call(self, method, params):
            if method == "Runtime.evaluate" and "getBoundingClientRect" in params.get(
                "expression", ""
            ):
                self.calls.append((method, params))
                return next(_responses)
            return super().call(method, params)

    _responses = iter(
        [
            _rect(10, 20, 4, 4),
            _rect(99, 99, 4, 4),
            _no_dom_element(),
        ]
    )
    transport = LiveTransport({}, evaluate={METRICS_MARKER: _identity_metrics()})
    resolver = Resolver(cdp=_client(transport), wmctrl=_wmctrl_client())
    first = resolver.resolve("Save", window_hint="Chromium")
    second = resolver.resolve("Save", window_hint="Chromium")
    assert (first.x, first.y) == (12, 22)
    assert (second.x, second.y) == (101, 101), "second resolve was served from the first"


# --------------------------------------------------------------------------
# build_default_resolver: degrade loudly, not silently (review H4)
# --------------------------------------------------------------------------


def test_build_default_resolver_warns_and_degrades_when_cdp_unavailable(monkeypatch, caplog):
    import thera.grounding.cdp as cdp_module
    import thera.grounding.resolver as resolver_module

    def no_browser(**kwargs):
        raise CdpError("could not reach http://127.0.0.1:9222/json")

    monkeypatch.setattr(cdp_module, "discover_page_websocket_url", no_browser)
    with caplog.at_level(logging.WARNING, logger="thera.grounding.resolver"):
        resolver = resolver_module.build_default_resolver(port=9222)
    assert resolver._cdp is None
    assert resolver._wmctrl is not None
    assert any("AT-SPI2/EWMH" in record.getMessage() for record in caplog.records)


def test_build_default_resolver_warns_when_websocket_client_is_missing(monkeypatch, caplog):
    import thera.grounding.cdp as cdp_module
    import thera.grounding.resolver as resolver_module

    monkeypatch.setattr(
        cdp_module, "discover_page_websocket_url", lambda **kwargs: "ws://127.0.0.1:9222/x"
    )

    def missing_import(url, **kwargs):
        raise CdpError(
            "the CDP grounding rung needs the `websocket-client` package; "
            "install it with `pip install websocket-client`"
        )

    monkeypatch.setattr(cdp_module, "WebSocketTransport", missing_import)
    with caplog.at_level(logging.WARNING, logger="thera.grounding.resolver"):
        resolver = resolver_module.build_default_resolver(port=9222)
    assert resolver._cdp is None
    assert resolver._wmctrl is not None
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "websocket-client" in messages
    assert "AT-SPI2/EWMH" in messages
