"""Capability probe tests.

The probe answers, for a running app: does it have a DOM to query, an a11y
tree to walk, or is it canvas that neither reaches? Every backend (CDP
reachability, AT-SPI2, canvas surface) is injected here, so these tests run
with no browser, no a11y bus, and no GPU.
"""

from __future__ import annotations

import pytest
from typing import Any

from thera.memory.probe import (
    CapabilityProbe,
    ProbeResult,
    probe_capabilities,
)


def _probe(**overrides) -> CapabilityProbe:
    """A probe with every rung stubbed to 'available' unless overridden."""
    defaults: dict[str, Any] = dict(
        cdp_reachable=lambda app: True,
        dom_selector_ok=lambda app: True,
        a11y_available=lambda app: True,
        canvas_probe=lambda app: False,
        cli_lookup=lambda app: None,
    )
    defaults.update(overrides)
    return CapabilityProbe(**defaults)


# --------------------------------------------------------------------------
# Happy paths — the three shapes ADR-0006 names
# --------------------------------------------------------------------------


def test_chromium_like_app_reports_dom_and_a11y():
    result = _probe().probe("chromium")
    assert isinstance(result, ProbeResult)
    assert result.profile.has_dom is True
    assert result.profile.has_a11y is True
    assert result.profile.is_canvas is False


def test_canvas_app_reports_canvas_and_no_dom_or_a11y():
    probe = _probe(
        cdp_reachable=lambda app: False,
        a11y_available=lambda app: False,
        canvas_probe=lambda app: True,
    )
    result = probe.probe("figma")
    assert result.profile.is_canvas is True
    assert result.profile.has_dom is False
    assert result.profile.has_a11y is False


def test_native_a11y_app_reports_a11y_without_dom():
    probe = _probe(cdp_reachable=lambda app: False, canvas_probe=lambda app: False)
    result = probe.probe("gedit")
    assert result.profile.has_dom is False
    assert result.profile.has_a11y is True
    assert result.profile.is_canvas is False


# --------------------------------------------------------------------------
# Cheapness — do not walk the waterfall when the first rung answers
# --------------------------------------------------------------------------


def test_canvas_app_short_circuits_before_a11y_query():
    """Canvas decides *canvas*, but never a11y — the rung is still asked.

    The vision gate is canvas + no DOM + no a11y (ADR-0006), so a canvas app
    with an accessible tree must NOT be vision-gated; has_a11y has to come
    from the rung, not from the canvas answer.
    """
    a11y_calls = []
    probe = _probe(
        cdp_reachable=lambda app: False,
        canvas_probe=lambda app: True,
        a11y_available=lambda app: a11y_calls.append(app) or False,
    )
    result = probe.probe("figma")

    assert a11y_calls == ["figma"]  # the rung ran; the negative is its answer
    assert result.profile.is_canvas is True
    assert result.profile.has_a11y is False
    assert result.vision_required is True


def test_canvas_app_with_a11y_tree_is_not_vision_required():
    probe = _probe(
        cdp_reachable=lambda app: False,
        canvas_probe=lambda app: True,
        a11y_available=lambda app: True,
    )
    result = probe.probe("figma")

    assert result.profile.is_canvas is True
    assert result.profile.has_a11y is True
    assert result.vision_required is False  # the gate's exact definition


def test_dom_present_short_circuits_before_canvas_probe():
    calls = []
    probe = _probe(
        cdp_reachable=lambda app: True,
        dom_selector_ok=lambda app: True,
        canvas_probe=lambda app: calls.append(app) or True,
    )
    probe.probe("chromium")
    assert calls == []


def test_selector_attempted_at_most_once():
    calls = []
    probe = _probe(
        cdp_reachable=lambda app: True,
        dom_selector_ok=lambda app: calls.append(app) or False,
    )
    probe.probe("chromium")
    assert calls == ["chromium"]


# --------------------------------------------------------------------------
# Graceful degradation — unavailable backends record a reason, never crash
# --------------------------------------------------------------------------


def test_cdp_unreachable_records_reason_and_no_dom():
    probe = _probe(cdp_reachable=lambda app: False, a11y_available=lambda app: False)
    result = probe.probe("some-app")
    assert result.profile.has_dom is False
    assert any("cdp" in r.lower() for r in result.reasons)


def test_a11y_unavailable_records_reason_and_no_a11y():
    probe = _probe(cdp_reachable=lambda app: False, a11y_available=lambda app: False)
    result = probe.probe("some-app")
    assert result.profile.has_a11y is False
    assert any("a11y" in r.lower() or "at-spi" in r.lower() for r in result.reasons)


def test_backend_raising_exception_is_reported_not_propagated():
    def boom(app):
        raise RuntimeError("bus not running")

    probe = _probe(cdp_reachable=boom, a11y_available=boom, canvas_probe=boom)
    result = probe.probe("some-app")
    assert result.profile.has_dom is False
    assert result.profile.has_a11y is False
    assert result.profile.is_canvas is False
    assert result.reasons  # at least one recorded


def test_all_backends_absent_still_returns_a_profile():
    def boom(app):
        raise RuntimeError("nope")

    result = _probe(cdp_reachable=boom, a11y_available=boom, canvas_probe=boom).probe("x")
    assert result.profile.app == "x"


# --------------------------------------------------------------------------
# Keying and CLI
# --------------------------------------------------------------------------


def test_probe_defaults_to_session_keying_for_webview():
    # An app with a reachable DOM is a browser/Electron: its UI is a page, so
    # the entry is session-scoped.
    result = _probe().probe("chromium")
    assert result.profile.keyed_by == "session"


def test_probe_uses_version_keying_for_native_apps():
    probe = _probe(cdp_reachable=lambda app: False, a11y_available=lambda app: True)
    result = probe.probe("gedit")
    assert result.profile.keyed_by == "version"


def test_probe_can_be_forced_to_version_keying_for_electron_app():
    # Some Electron apps are stable enough that the caller knows better than
    # the heuristic; explicit keying wins.
    result = _probe().probe("code", keyed_by="version")
    assert result.profile.keyed_by == "version"


def test_cli_lookup_result_is_recorded():
    probe = _probe(cli_lookup=lambda app: True)
    result = probe.probe("spotify")
    assert result.profile.has_cli is True


def test_cli_lookup_none_when_unknown():
    probe = _probe(cli_lookup=lambda app: None)
    result = probe.probe("spotify")
    assert result.profile.has_cli is None


# --------------------------------------------------------------------------
# Honesty — no capability may be fabricated
# --------------------------------------------------------------------------


def test_dom_success_still_queries_a11y_and_never_fabricates_it():
    """A working DOM does not imply an AT-SPI2 tree; a11y must be probed."""
    a11y_calls = []

    def a11y_backend(app):
        a11y_calls.append(app)
        return False

    result = _probe(a11y_available=a11y_backend).probe("chromium")

    assert result.profile.has_dom is True
    assert a11y_calls == ["chromium"]  # the rung ran, was not guessed
    assert result.profile.has_a11y is False


def test_default_a11y_backend_is_conservative_until_wired():
    """No real AT-SPI2 tree query exists yet (ticket 13); the default must
    answer False for every app rather than claim a11y from an env var."""
    result = CapabilityProbe().probe("gedit")

    assert result.profile.has_a11y is False
    assert any("at-spi" in r.lower() or "a11y" in r.lower() for r in result.reasons)


def test_probe_records_cli_via_pc_profile_binary_check():
    probe = _probe(cli_lookup=lambda app: None, known_binaries=["spotify", "code"])
    result = probe.probe("spotify")
    assert result.profile.has_cli is True


def test_known_binaries_snapshot_answers_negatives_definitively():
    """The PATH scan is the authoritative snapshot: absence means no CLI.

    ``False`` — not ``None`` — for anything not on the machine, or the
    profile-backed probe would leave has_cli unknown forever for exactly
    the apps the profile already ruled out.
    """
    probe = _probe(cli_lookup=None, known_binaries=["spotify", "code"])
    assert probe.probe("gedit").profile.has_cli is False


def test_known_binaries_match_case_insensitively():
    """App names casefold everywhere in this layer; the snapshot must too."""
    assert _probe(cli_lookup=None, known_binaries=["Spotify"]).probe("spotify").profile.has_cli is True
    assert _probe(cli_lookup=None, known_binaries=["spotify"]).probe("Spotify").profile.has_cli is True


# --------------------------------------------------------------------------
# Module-level convenience
# --------------------------------------------------------------------------


def test_probe_capabilities_convenience_wrapper_works():
    result = probe_capabilities(
        "chromium",
        cdp_reachable=lambda app: True,
        dom_selector_ok=lambda app: True,
        a11y_available=lambda app: True,
        canvas_probe=lambda app: False,
    )
    assert result.profile.has_dom is True
    assert result.profile.has_a11y is True


def test_probe_result_carries_reasons_as_tuple_for_immutability():
    result = _probe().probe("chromium")
    assert isinstance(result.reasons, tuple)
