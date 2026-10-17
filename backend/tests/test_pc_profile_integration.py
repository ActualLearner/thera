"""Integration: build a PC profile from fixtures, store probed capabilities.

Ties the three modules together the way boot does, entirely under ``tmp_path``.
"""

from __future__ import annotations

import pytest

from thera.memory.capabilities import CapabilityStore
from thera.memory.pc_profile import build_pc_profile
from thera.memory.probe import CapabilityProbe


def _write(directory, filename, body):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(body, encoding="utf-8")


def test_profile_feeds_probe_cli_detection_and_store_persists(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    spotify = bindir / "spotify"
    spotify.write_text("#!/bin/sh\n")
    spotify.chmod(0o755)

    apps = tmp_path / "applications"
    _write(
        apps,
        "spotify.desktop",
        "[Desktop Entry]\nType=Application\nName=Spotify\nExec=/usr/bin/flatpak run com.spotify.Client\n",
    )

    profile = build_pc_profile(
        desktop_dirs=[apps],
        path_dirs=[bindir],
        home=tmp_path,
        env={"XDG_SESSION_TYPE": "x11"},
        flatpak_list_output="com.spotify.Client\tSpotify\n",
    )

    # The profile knows the app three ways: a desktop entry, a flatpak id, and
    # (via the injected PATH) a binary. Probed capabilities then record CLI.
    assert profile.find_app("spotify") is not None
    assert profile.find_flatpak("Spotify").invocation == "flatpak run com.spotify.Client"
    assert profile.has_binary("spotify")

    result = CapabilityProbe(
        cdp_reachable=lambda app: False,
        canvas_probe=lambda app: False,
        a11y_available=lambda app: False,
        known_binaries=profile.path_binaries,
    ).probe("spotify")

    assert result.profile.has_cli is True
    assert result.profile.keyed_by == "version"

    store = CapabilityStore(path=tmp_path / "capabilities.json", version_hash="v1")
    store.put(result.profile)
    assert store.get("spotify").has_cli is True


def test_canvas_app_from_fixtures_is_flagged_vision_required(tmp_path):
    result = CapabilityProbe(
        a11y_available=lambda app: False,
        canvas_probe=lambda app: True,
        cdp_reachable=lambda app: False,
    ).probe("figma")
    # The gate is canvas + no DOM + no a11y — each leg measured, none guessed.
    assert result.vision_required is True

    accessible_canvas = CapabilityProbe(
        a11y_available=lambda app: True,
        canvas_probe=lambda app: True,
        cdp_reachable=lambda app: False,
    ).probe("figma")
    # An accessible tree rescues the app from the vision gate.
    assert accessible_canvas.vision_required is False
