"""AT-SPI2 rung tests.

The rung is written against an injectable AT-SPI2 access seam, so everything
here runs in-process: no accessibility bus, no `pyatspi` import, no desktop
session. The fake access objects exercise the real decision logic (tree walk,
label normalisation, visibility/geometry guards, timeout mapping) while the
live `pyatspi` adapter remains pending a desktop session.

Resolver tests cover the two gates this ticket adds: the capability profile
decides whether the rung is in the ladder at all, and the injectable
capability probe decides whether the machine can serve it.
"""

from __future__ import annotations

import logging
from typing import get_args

import pytest
from thera.grounding.cdp import CdpError

from thera.contracts import CapabilityProfile, GroundingMethod
from thera.grounding import atspi
from thera.grounding.atspi import (
    AtspiAccessError,
    AtspiAvailable,
    AtspiCapability,
    AtspiCapabilityResult,
    AtspiClient,
    AtspiError,
    AtspiHit,
    AtspiLookup,
    AtspiLookupResult,
    AtspiMiss,
    AtspiNode,
    AtspiProbeError,
    AtspiTimeoutError,
    AtspiUnavailable,
    AtspiUnavailableError,
    PyatspiAccess,
    describe_capability,
    describe_lookup,
    find_in_tree,
    normalise_label,
)
from thera.grounding.cdp import CdpClient, FakeCdpTransport
from thera.grounding.ewmh import WmctrlClient
from thera.grounding.resolver import Resolver

# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _node(
    name: str,
    *,
    role: str = "push button",
    x: int = 100,
    y: int = 200,
    width: int = 40,
    height: int = 20,
    states: frozenset[str] = frozenset({"showing"}),
    children: tuple[AtspiNode, ...] = (),
) -> AtspiNode:
    return AtspiNode(
        role=role,
        name=name,
        x=x,
        y=y,
        width=width,
        height=height,
        states=states,
        children=children,
    )


def _available() -> AtspiCapabilityResult:
    return AtspiAvailable()


class FakeAccess:
    """In-process `AtspiAccess`: a canned tree, or a canned exception."""

    def __init__(
        self,
        tree: AtspiNode | None = None,
        error: Exception | None = None,
        result: object | None = None,
    ) -> None:
        self.tree = tree
        self.error = error
        self.result = result
        self.calls: list[tuple[str | None, int]] = []

    def read_tree(self, window_hint: str | None, *, timeout_ms: int) -> AtspiNode | None:
        self.calls.append((window_hint, timeout_ms))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result  # type: ignore[return-value]
        return self.tree


def _client(
    tree: AtspiNode | None = None,
    *,
    error: Exception | None = None,
    result: object | None = None,
    probe=_available,
    timeout_ms: int = atspi.DEFAULT_TIMEOUT_MS,
) -> tuple[AtspiClient, FakeAccess]:
    access = FakeAccess(tree=tree, error=error, result=result)
    return AtspiClient(access, probe=probe, timeout_ms=timeout_ms), access


_EMPTY_CDP_RESPONSES: dict[str, "str | CdpError"] = {
    "Runtime.evaluate": '{"result": {"type": "undefined"}}',
    "Accessibility.getFullAXTree": '{"nodes": []}',
}


def _empty_cdp() -> FakeCdpTransport:
    return FakeCdpTransport(_EMPTY_CDP_RESPONSES)


def _wmctrl_client() -> WmctrlClient:
    def runner(argv):
        if argv[0] == "wmctrl":
            return "0x03a0000a  0 300  200  800  600  host Calculator\n"
        return "_NET_FRAME_EXTENTS(CARDINAL) = 1, 1, 28, 1\n"

    return WmctrlClient(runner=runner)


def _resolver(
    client: AtspiClient | None = None,
    *,
    cdp: CdpClient | None = None,
):
    return Resolver(
        cdp=cdp if cdp is not None else CdpClient(_empty_cdp()),
        wmctrl=_wmctrl_client(),
        atspi=client,
    )


def _native_profile(*, has_a11y: bool) -> CapabilityProfile:
    return CapabilityProfile(
        app="gedit",
        has_cli=True,
        has_dom=False,
        has_a11y=has_a11y,
        is_canvas=False,
        keyed_by="version",
    )


# --------------------------------------------------------------------------
# Tagged union shape (B3) + exhaustiveness evidence
# --------------------------------------------------------------------------

_LOOKUP_VARIANTS: tuple[AtspiLookupResult, ...] = (
    AtspiHit(x=1, y=2),
    AtspiMiss(),
    AtspiError(reason="boom"),
)

_CAPABILITY_VARIANTS: tuple[AtspiCapabilityResult, ...] = (
    AtspiAvailable(),
    AtspiUnavailable(reason="no bindings"),
    AtspiProbeError(reason="probe raised"),
)


def test_lookup_union_has_one_variant_per_discriminator():
    assert {type(v) for v in _LOOKUP_VARIANTS} == set(get_args(AtspiLookupResult))
    tags = {v.tag for v in _LOOKUP_VARIANTS}
    assert tags == {atspi.AtspiLookupTag.HIT, atspi.AtspiLookupTag.MISS, atspi.AtspiLookupTag.ERROR}


def test_capability_union_has_one_variant_per_discriminator():
    assert {type(v) for v in _CAPABILITY_VARIANTS} == set(get_args(AtspiCapabilityResult))
    tags = {v.tag for v in _CAPABILITY_VARIANTS}
    assert tags == {
        atspi.AtspiCapabilityTag.AVAILABLE,
        atspi.AtspiCapabilityTag.UNAVAILABLE,
        atspi.AtspiCapabilityTag.PROBE_ERROR,
    }


def test_describe_lookup_is_exhaustive_for_every_variant():
    descriptions = [describe_lookup(v) for v in _LOOKUP_VARIANTS]
    assert len(set(descriptions)) == len(descriptions)
    assert "hit" in descriptions[0]
    assert "miss" in descriptions[1]
    assert "boom" in descriptions[2]


def test_describe_capability_is_exhaustive_for_every_variant():
    descriptions = [describe_capability(v) for v in _CAPABILITY_VARIANTS]
    assert len(set(descriptions)) == len(descriptions)
    assert "available" in descriptions[0]
    assert "no bindings" in descriptions[1]
    assert "probe raised" in descriptions[2]


def test_a_future_lookup_variant_reaches_assert_never_loudly():
    # B3/B5: an unhandled variant is a logic error, not data — it must crash
    # the exhaustive match instead of silently degrading.
    class FutureLookup(AtspiLookup):
        pass

    with pytest.raises(AssertionError):
        describe_lookup(FutureLookup())


def test_a_future_capability_variant_reaches_assert_never_loudly():
    class FutureCapability(AtspiCapability):
        pass

    with pytest.raises(AssertionError):
        describe_capability(FutureCapability())


# --------------------------------------------------------------------------
# Label normalisation
# --------------------------------------------------------------------------


def test_normalise_strips_gtk_and_qt_mnemonic_markers():
    assert normalise_label("_Save") == "save"
    assert normalise_label("&Close") == "close"
    assert normalise_label("Save &Close") == "save close"


def test_normalise_keeps_a_literal_ampersand_that_is_not_a_mnemonic():
    # The marker is narrow on purpose: `&` before a space is conjunction data,
    # not an accelerator (Qt spells a literal ampersand as `&&`, not `& `).
    assert normalise_label("Save & Exit") == "save & exit"


def test_normalise_casefolds_collapses_whitespace_and_trims_punctuation():
    assert normalise_label("  SAVE   As…  ") == "save as"
    assert normalise_label("Save!") == "save"
    assert normalise_label("(Close)") == "close"


def test_normalise_keeps_inner_underscores_in_words():
    # Only an accelerator marker (before a word character at a word start) is
    # removed; a real underscore inside a name is data.
    assert normalise_label("file_name") == "file_name"


# --------------------------------------------------------------------------
# Tree parsing -> normalised match
# --------------------------------------------------------------------------


def test_exact_normalised_match_wins_over_a_longer_contains_match():
    tree = _node(
        "Save as",
        x=0,
        y=0,
        width=200,
        height=40,
        children=(
            _node("Save", x=100, y=200, width=40, height=20),
        ),
    )
    lookup = find_in_tree(tree, "save")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (120, 210)


def test_match_is_case_and_mnemonic_insensitive():
    tree = _node("_Save", x=50, y=60, width=10, height=10)
    lookup = find_in_tree(tree, "SAVE")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (55, 65)


def test_contains_match_when_no_exact_match_exists():
    tree = _node("Save as…", x=70, y=80, width=10, height=10)
    lookup = find_in_tree(tree, "save")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (75, 85)


def test_smallest_area_breaks_a_score_tie():
    tree = _node(
        "panel",
        x=0,
        y=0,
        width=800,
        height=600,
        role="panel",
        children=(
            _node("Save", x=0, y=0, width=200, height=60),
            _node("Save", x=300, y=300, width=40, height=20),
        ),
    )
    lookup = find_in_tree(tree, "save")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (320, 310)


def test_empty_target_is_a_miss_not_a_match_everything():
    assert isinstance(find_in_tree(_node("Save"), "   "), AtspiMiss)


def test_no_matching_name_is_a_miss():
    assert isinstance(find_in_tree(_node("Cancel"), "Save"), AtspiMiss)


def test_hidden_nodes_are_not_candidates():
    tree = _node(
        "Save",
        states=frozenset({"hidden"}),
        children=(_node("Close", states=frozenset({"showing"})),),
    )
    assert isinstance(find_in_tree(tree, "save"), AtspiMiss)


def test_unknown_states_are_not_treated_as_hidden():
    # Empty state sets mean "the adapter could not read states", not "hidden":
    # the geometry is still the evidence, and evidence is not fabricated away.
    assert isinstance(find_in_tree(_node("Save", states=frozenset()), "save"), AtspiHit)


@pytest.mark.parametrize(
    "corrupt",
    [
        dict(x=None),
        dict(width=0),
        dict(height=-4),
        dict(x=40000),
        dict(y=40000),
    ],
)
def test_corrupt_geometry_claims_nothing(corrupt):
    tree = _node("Save", **corrupt)
    assert isinstance(find_in_tree(tree, "save"), AtspiMiss)


def test_centre_is_computed_in_screen_pixels_without_scaling():
    # AT-SPI2's DESKTOP_COORDS is already the screen coordinate space that
    # xdotool addresses, exactly like the EWMH rung — no dpr conversion.
    lookup = find_in_tree(_node("Save", x=300, y=200, width=41, height=21), "save")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (320, 210)  # 300 + 41//2, 200 + 21//2


# --------------------------------------------------------------------------
# AtspiClient: hit | miss | error mapping
# --------------------------------------------------------------------------


def test_client_hit_reads_the_tree_and_returns_a_hit():
    client, access = _client(_node("Save", x=10, y=20, width=10, height=10))
    lookup = client.find_element("save", window_hint="Calculator")
    assert isinstance(lookup, AtspiHit)
    assert (lookup.x, lookup.y) == (15, 25)
    assert access.calls == [("Calculator", atspi.DEFAULT_TIMEOUT_MS)]


def test_client_passes_an_explicit_timeout_budget():
    client, access = _client(_node("Save"))
    client.find_element("save", timeout_ms=125)
    assert access.calls[0][1] == 125


def test_client_miss_is_a_miss():
    client, _ = _client(_node("Cancel"))
    assert isinstance(client.find_element("Save"), AtspiMiss)


def test_client_timeout_becomes_a_labelled_error_not_an_exception():
    client, _ = _client(error=AtspiTimeoutError("budget exhausted"), timeout_ms=500)
    lookup = client.find_element("Save")
    assert isinstance(lookup, AtspiError)
    assert "timed out" in lookup.reason
    assert "500" in lookup.reason


def test_client_unavailable_access_becomes_a_labelled_error():
    client, _ = _client(error=AtspiUnavailableError("no a11y bus"))
    lookup = client.find_element("Save")
    assert isinstance(lookup, AtspiError)
    assert "no a11y bus" in lookup.reason


def test_client_unexpected_access_failure_degrades_with_the_exception_named():
    client, _ = _client(error=RuntimeError("D-Bus connection reset"))
    lookup = client.find_element("Save")
    assert isinstance(lookup, AtspiError)
    assert "RuntimeError" in lookup.reason
    assert "D-Bus connection reset" in lookup.reason


def test_client_corrupt_access_result_claims_nothing():
    client, _ = _client(result={"not": "a tree"})
    lookup = client.find_element("Save")
    assert isinstance(lookup, AtspiError)
    assert "dict" in lookup.reason


def test_client_capability_returns_the_probe_variant():
    available, _ = _client(probe=lambda: AtspiAvailable())
    unavailable, _ = _client(probe=lambda: AtspiUnavailable(reason="no bindings"))
    assert isinstance(available.capability(), AtspiAvailable)
    assert isinstance(unavailable.capability(), AtspiUnavailable)
    assert unavailable.capability().reason == "no bindings"


def test_client_capability_converts_a_raising_probe():
    def boom() -> AtspiCapabilityResult:
        raise RuntimeError("import exploded")

    client, _ = _client(probe=boom)
    capability = client.capability()
    assert isinstance(capability, AtspiProbeError)
    assert "RuntimeError" in capability.reason
    assert "import exploded" in capability.reason


def test_client_capability_converts_a_wrong_shaped_probe_result():
    client, _ = _client(probe=lambda: {"available": True})
    capability = client.capability()
    assert isinstance(capability, AtspiProbeError)
    assert "dict" in capability.reason


def test_client_rejects_a_non_callable_probe_at_construction():
    with pytest.raises(ValueError):
        AtspiClient(FakeAccess(), probe=AtspiAvailable())


def test_client_rejects_a_non_positive_timeout_at_construction():
    with pytest.raises(ValueError):
        AtspiClient(FakeAccess(), probe=_available, timeout_ms=0)


# --------------------------------------------------------------------------
# Resolver: profile gate (is the rung in the ladder?)
# --------------------------------------------------------------------------


def test_unknown_profile_ladder_includes_at_spi2_before_ewmh():
    assert _resolver().rung_order(None) == (
        GroundingMethod.DOM,
        GroundingMethod.AX_TREE,
        GroundingMethod.AT_SPI2,
        GroundingMethod.EWMH,
    )


def test_a11y_native_profile_ladder_includes_at_spi2():
    order = _resolver().rung_order(_native_profile(has_a11y=True))
    assert GroundingMethod.AT_SPI2 in order
    assert order[-1] is GroundingMethod.EWMH


def test_profile_without_a11y_excludes_at_spi2_entirely():
    order = _resolver().rung_order(_native_profile(has_a11y=False))
    assert GroundingMethod.AT_SPI2 not in order


def test_dom_capable_profile_never_includes_at_spi2():
    # ADR-0006's chromium example: DOM -> AX tree -> done. Never touch AT-SPI2.
    chromium = CapabilityProfile(
        app="chromium",
        has_cli=True,
        has_dom=True,
        has_a11y=True,
        is_canvas=False,
        keyed_by="session",
    )
    order = _resolver().rung_order(chromium)
    assert GroundingMethod.AT_SPI2 not in order
    assert order == (
        GroundingMethod.DOM,
        GroundingMethod.AX_TREE,
        GroundingMethod.EWMH,
    )


def test_canvas_profile_excludes_at_spi2_and_keeps_ewmh():
    canvas = CapabilityProfile(
        app="figma",
        has_cli=None,
        has_dom=False,
        has_a11y=False,
        is_canvas=True,
        keyed_by="session",
    )
    assert _resolver().rung_order(canvas) == (GroundingMethod.EWMH,)


# --------------------------------------------------------------------------
# Resolver: waterfall insertion + runtime capability gate
# --------------------------------------------------------------------------


def test_dom_and_ax_miss_falls_through_to_at_spi2_hit():
    client, access = _client(_node("Save", x=400, y=500, width=40, height=20))
    resolver = _resolver(client)
    result = resolver.resolve("Save", window_hint="Calculator")
    assert result.found
    assert (result.x, result.y) == (420, 510)
    assert result.method is GroundingMethod.AT_SPI2
    assert access.calls == [("Calculator", atspi.DEFAULT_TIMEOUT_MS)]


def test_at_spi2_runs_before_ewmh_for_window_targets():
    # "close" would ground via the EWMH frame-button computation, but AT-SPI2
    # sits earlier in the ladder and a real Close button must win.
    client, _ = _client(_node("Close", x=700, y=10, width=20, height=20))
    resolver = _resolver(client)
    result = resolver.resolve("close", window_hint="Calculator")
    assert result.found
    assert result.method is GroundingMethod.AT_SPI2
    assert (result.x, result.y) == (710, 20)


def test_at_spi2_miss_falls_through_to_ewmh():
    client, _ = _client(_node("Cancel"))
    resolver = _resolver(client)
    result = resolver.resolve("minimize", window_hint="Calculator")
    assert result.found
    assert result.method is GroundingMethod.EWMH


def test_at_spi2_access_error_is_logged_and_falls_through(caplog):
    client, _ = _client(error=AtspiAccessError("bus vanished"))
    resolver = _resolver(client)
    with caplog.at_level(logging.INFO, logger="thera.grounding.resolver"):
        result = resolver.resolve("minimize", window_hint="Calculator")
    assert result.found
    assert result.method is GroundingMethod.EWMH
    assert any(
        "AT-SPI2" in r.getMessage() and "bus vanished" in r.getMessage()
        for r in caplog.records
    )


def test_at_spi2_timeout_is_logged_and_falls_through(caplog):
    client, _ = _client(error=AtspiTimeoutError("slow"))
    resolver = _resolver(client)
    with caplog.at_level(logging.INFO, logger="thera.grounding.resolver"):
        result = resolver.resolve("minimize", window_hint="Calculator")
    assert result.found
    assert result.method is GroundingMethod.EWMH
    assert any("timed out" in r.getMessage() for r in caplog.records)


def test_probe_unavailable_skips_the_rung_without_reading_a_tree(caplog):
    client, access = _client(
        _node("Save"),
        probe=lambda: AtspiUnavailable(reason="pyatspi bindings not importable"),
    )
    resolver = _resolver(client)
    with caplog.at_level(logging.INFO, logger="thera.grounding.resolver"):
        result = resolver.resolve("Save", window_hint="Calculator")
    assert access.calls == [], "the tree was read despite the probe saying unavailable"
    assert result.found is False
    assert any(
        "AT-SPI2 rung skipped" in r.getMessage()
        and "pyatspi bindings not importable" in r.getMessage()
        for r in caplog.records
    )


def test_probe_failure_skips_the_rung_labelled_and_never_raises(caplog):
    def boom() -> AtspiCapabilityResult:
        raise RuntimeError("probe crashed")

    client, access = _client(_node("Save"), probe=boom)
    resolver = _resolver(client)
    with caplog.at_level(logging.WARNING, logger="thera.grounding.resolver"):
        result = resolver.resolve("Save", window_hint="Calculator")
    assert access.calls == []
    assert result.found is False
    assert any(
        "probe failed" in r.getMessage() and "probe crashed" in r.getMessage()
        for r in caplog.records
    )


def test_profile_without_a11y_never_consults_the_at_spi2_seam():
    client, access = _client(_node("Save"))
    resolver = _resolver(client)
    result = resolver.resolve(
        "minimize",
        window_hint="Calculator",
        profile=_native_profile(has_a11y=False),
    )
    assert result.found
    assert result.method is GroundingMethod.EWMH
    assert access.calls == []


def test_browser_profile_never_consults_the_at_spi2_seam():
    chromium = CapabilityProfile(
        app="chromium",
        has_cli=True,
        has_dom=True,
        has_a11y=True,
        is_canvas=False,
        keyed_by="session",
    )
    client, access = _client(_node("Save"))
    resolver = _resolver(client)
    result = resolver.resolve("Save", window_hint="Chromium", profile=chromium)
    assert result.found is False
    assert access.calls == []


def test_build_default_resolver_wires_the_atspi_client_even_without_chrome(monkeypatch):
    import thera.grounding.cdp as cdp_module
    import thera.grounding.resolver as resolver_module

    def no_browser(**kwargs):
        raise cdp_module.CdpError("could not reach http://127.0.0.1:9222/json")

    monkeypatch.setattr(cdp_module, "discover_page_websocket_url", no_browser)
    resolver = resolver_module.build_default_resolver(port=9222)
    assert resolver._cdp is None
    assert isinstance(resolver._atspi, AtspiClient)


# --------------------------------------------------------------------------
# Real pyatspi adapter: traversal logic tested against a fake `pyatspi` module.
# The D-Bus/pyatspi binding itself is pending a desktop session; see the
# ticket file. No real import happens in these tests.
# --------------------------------------------------------------------------


class _Extents:
    def __init__(self, x, y, width, height):
        self.x = x
        self.y = y
        self.width = width
        self.height = height


class _State:
    def __init__(self, flags):
        self._flags = set(flags)

    def contains(self, flag):
        return flag in self._flags


class _Component:
    def __init__(self, extents):
        self._extents = extents

    def getExtents(self, coords):
        return self._extents


class _Accessible:
    def __init__(
        self,
        name,
        role,
        *,
        extents=None,
        children=(),
        states=(),
        child_count=None,
        child_error=None,
        child_errors=None,
        name_error=None,
    ):
        self._name = name
        self._role = role
        self._extents = extents
        self._children = list(children)
        self._states = set(states)
        self._child_count = child_count
        self._child_error = child_error
        self._child_errors = dict(child_errors or {})
        self._name_error = name_error

    @property
    def name(self):
        if self._name_error is not None:
            raise self._name_error
        return self._name

    @property
    def childCount(self):
        if self._child_count is not None:
            return self._child_count
        return len(self._children)

    def getChildAtIndex(self, index):
        if index in self._child_errors:
            raise self._child_errors[index]
        if self._child_error is not None:
            raise self._child_error
        return self._children[index]

    def getRoleName(self):
        return self._role

    def queryComponent(self):
        if self._extents is None:
            raise RuntimeError("no component interface")
        return _Component(self._extents)

    def getState(self):
        return _State(self._states)


class _FakeRegistry:
    def __init__(self, desktop):
        self._desktop = desktop

    def getDesktop(self, index):
        return self._desktop


class _FakePyatspi:
    STATE_SHOWING = 1
    STATE_VISIBLE = 2
    STATE_ENABLED = 4
    DESKTOP_COORDS = 0

    def __init__(self, desktop):
        self.Registry = _FakeRegistry(desktop)


def _tree_accessible(*apps):
    return _Accessible("desktop", "desktop", children=apps)


def _app(*frames):
    return _Accessible("main", "application", children=frames)


def _frame(name, *children):
    return _Accessible(
        name,
        "frame",
        extents=_Extents(0, 0, 800, 600),
        children=children,
        states=(1, 2),
    )


def test_pyatspi_access_selects_the_frame_matching_the_window_hint():
    save = _Accessible(
        "Save",
        "push button",
        extents=_Extents(400, 500, 40, 20),
        states=(1,),
    )
    other = _Accessible(
        "Other",
        "push button",
        extents=_Extents(1, 2, 3, 4),
        states=(1,),
    )
    module = _FakePyatspi(
        _tree_accessible(
            _app(_frame("Text Editor", other)),
            _app(_frame("Calculator", save)),
        )
    )
    access = PyatspiAccess(module=module)
    tree = access.read_tree("calc", timeout_ms=500)
    assert tree is not None
    assert tree.name == "Calculator"
    assert [child.name for child in tree.children] == ["Save"]
    assert (tree.children[0].x, tree.children[0].y) == (400, 500)


def test_pyatspi_access_without_a_hint_uses_the_first_named_frame():
    module = _FakePyatspi(
        _tree_accessible(
            _app(_frame("", _Accessible("Ignored", "push button"))),
            _app(_frame("Calculator", _Accessible("Save", "push button"))),
        )
    )
    tree = PyatspiAccess(module=module).read_tree(None, timeout_ms=500)
    assert tree is not None
    assert tree.name == "Calculator"


def test_pyatspi_access_returns_none_when_no_frame_matches():
    module = _FakePyatspi(_tree_accessible(_app(_frame("Calculator"))))
    assert PyatspiAccess(module=module).read_tree("editor", timeout_ms=500) is None


def test_pyatspi_access_maps_extents_and_visibility_states():
    module = _FakePyatspi(
        _tree_accessible(
            _app(
                _frame(
                    "Calculator",
                    _Accessible(
                        "Save",
                        "push button",
                        extents=_Extents(1, 2, 3, 4),
                        states=(1,),
                    ),
                    _Accessible("NoStates", "push button"),
                    _Accessible("NoGeometry", "label"),
                )
            )
        )
    )
    tree = PyatspiAccess(module=module).read_tree("Calculator", timeout_ms=500)
    assert tree is not None
    save, no_states, label = tree.children
    assert (save.x, save.y, save.width, save.height) == (1, 2, 3, 4)
    assert save.states == frozenset({"showing"})
    assert no_states.states == frozenset(), "unreadable states must stay unknown, not hidden"
    assert (label.x, label.y, label.width, label.height) == (None, None, None, None)
    assert save.role == "push button"


def test_pyatspi_access_caps_depth():
    deep = _Accessible("leaf", "push button", extents=_Extents(1, 1, 1, 1))
    for _ in range(5):
        deep = _Accessible("wrapper", "panel", extents=_Extents(0, 0, 10, 10), children=[deep])
    module = _FakePyatspi(_tree_accessible(_app(_frame("Calculator", deep))))
    tree = PyatspiAccess(module=module, max_depth=2).read_tree("Calculator", timeout_ms=500)
    assert tree is not None
    depth = 0
    node = tree
    while node.children:
        node = node.children[0]
        depth += 1
    assert depth == 2


def test_pyatspi_access_raises_timeout_when_the_budget_is_exhausted():
    ticks = iter([0.0, 10.0, 10.0, 10.0])
    module = _FakePyatspi(_tree_accessible(_app(_frame("Calculator"))))
    with pytest.raises(AtspiTimeoutError):
        PyatspiAccess(module=module, clock=lambda: next(ticks, 10.0)).read_tree(
            "Calculator", timeout_ms=500
        )


class _CountingChildError(_Accessible):
    """An accessible whose getChildAtIndex calls are observable."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.child_calls = 0

    def getChildAtIndex(self, index):
        self.child_calls += 1
        return super().getChildAtIndex(index)


def test_pyatspi_access_bounds_enumeration_when_childcount_is_corrupt():
    """A corrupt ``childCount=1e9`` cannot spin the walk: a child probe that
    always fails is skipped, so the lookup degrades to a labeled MISS with a
    bounded getChildAtIndex call count (M-B)."""

    desktop = _CountingChildError(
        "desktop", "desktop", child_count=10**9, child_error=RuntimeError("bus hung")
    )
    module = _FakePyatspi(desktop)
    access = PyatspiAccess(module=module, max_nodes=20)

    tree = access.read_tree("Calculator", timeout_ms=500)

    assert tree is None, "nothing enumerable is claimed: degrade to MISS"
    assert desktop.child_calls <= 20, "getChildAtIndex calls must stay within the budget"


def test_pyatspi_access_closes_the_deadline_between_child_reads():
    """The deadline is re-checked *between* getChildAtIndex calls, so a
    slow-but-alive bus behind a huge childCount converts into a bounded
    AtspiTimeoutError instead of an unbounded stall (M-B): each child read
    costs one second of fake bus time against a 500 ms timeout."""

    class _SlowBus(_CountingChildError):
        def __init__(self, clock, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._tick = clock

        def getChildAtIndex(self, index):
            self.child_calls += 1
            self._tick[0] += 1.0  # one child read == one slow bus round trip
            raise RuntimeError("bus hung")

    tick = [0.0]
    desktop = _SlowBus(tick, "desktop", "desktop", child_count=10**9)
    module = _FakePyatspi(desktop)

    access = PyatspiAccess(module=module, max_nodes=20, clock=lambda: tick[0])

    with pytest.raises(AtspiTimeoutError):
        access.read_tree("Calculator", timeout_ms=500)
    assert desktop.child_calls <= 20, "slow child reads must stay within the budget"


def test_pyatspi_access_skips_a_child_that_raises():
    broken = _Accessible("Broken", "push button")
    good = _Accessible("Save", "push button", extents=_Extents(1, 2, 3, 4), states=(1,))
    frame = _Accessible(
        "Calculator",
        "frame",
        extents=_Extents(0, 0, 800, 600),
        children=[broken, good],
        states=(1, 2),
        child_errors={0: RuntimeError("gone")},
    )
    module = _FakePyatspi(_tree_accessible(_app(frame)))
    tree = PyatspiAccess(module=module).read_tree("Calculator", timeout_ms=500)
    assert tree is not None
    assert [child.name for child in tree.children] == ["Save"]


def test_pyatspi_access_treats_a_raising_name_as_empty():
    broken_name = _Accessible("Save", "push button", name_error=RuntimeError("gone"))
    module = _FakePyatspi(_tree_accessible(_app(_frame("Calculator", broken_name))))
    tree = PyatspiAccess(module=module).read_tree("Calculator", timeout_ms=500)
    assert tree is not None
    assert tree.children[0].name == ""
