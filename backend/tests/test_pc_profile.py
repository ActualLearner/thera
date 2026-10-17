"""PC Profile scanner + boot build tests (ADR-0006 layer 1, ADR-0002 boot).

The scanner is exercised against fixture directories via the injectable base
paths — the real ``/usr/share/applications`` and ``$PATH`` are never consulted.
Boot build runs the same injected scanner and proves the ADR-0002 orchestration:
rescan -> atomic write -> return.
"""

from __future__ import annotations

import json

import pytest

from thera.memory.pc_profile import (
    DesktopApp,
    PcProfile,
    boot_pc_profile,
    build_pc_profile,
    default_profile_path,
    load_pc_profile,
    parse_desktop_file,
    write_pc_profile,
)

# --------------------------------------------------------------------------
# .desktop parsing
# --------------------------------------------------------------------------


def test_parse_desktop_file_reads_name_and_exec():
    text = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Spotify\n"
        "Exec=/usr/bin/spotify --uri=%U\n"
        "Icon=spotify\n"
    )
    app = parse_desktop_file(text)
    assert app is not None
    assert app.name == "Spotify"
    assert app.exec_line == "/usr/bin/spotify --uri=%U"
    assert app.no_display is False


def test_parse_desktop_file_prefers_plain_name_over_localised():
    text = (
        "[Desktop Entry]\n"
        "Name=Firefox\n"
        "Name[de]=Feuerfuchs\n"
        "Exec=firefox %u\n"
    )
    app = parse_desktop_file(text)
    assert app is not None
    assert app.name == "Firefox"


def test_parse_desktop_file_flags_nodisplay():
    text = "[Desktop Entry]\nName=Secret\nExec=/bin/x\nNoDisplay=true\n"
    app = parse_desktop_file(text)
    assert app is not None
    assert app.no_display is True


def test_parse_desktop_file_rejects_non_application_types():
    text = "[Desktop Entry]\nType=Link\nName=A Link\nURL=https://example.com\n"
    assert parse_desktop_file(text) is None


def test_parse_desktop_file_rejects_missing_exec():
    text = "[Desktop Entry]\nType=Application\nName=No Exec\n"
    assert parse_desktop_file(text) is None


def test_parse_desktop_file_ignores_actions_and_keys_outside_desktop_entry():
    text = (
        "[Desktop Entry]\n"
        "Name=Real\n"
        "Exec=real %U\n"
        "\n"
        "[Desktop Action new-window]\n"
        "Name=New Window\n"
        "Exec=real --new\n"
    )
    app = parse_desktop_file(text)
    assert app is not None
    assert app.name == "Real"
    assert app.exec_line == "real %U"


# --------------------------------------------------------------------------
# build_pc_profile
# --------------------------------------------------------------------------


def _write_desktop(directory, filename, body):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_text(body, encoding="utf-8")


def test_build_pc_profile_scans_injected_desktop_dirs(tmp_path):
    system = tmp_path / "system-apps"
    user = tmp_path / "user-apps"
    _write_desktop(system, "spotify.desktop", "[Desktop Entry]\nType=Application\nName=Spotify\nExec=/usr/bin/spotify\n")
    _write_desktop(user, "code.desktop", "[Desktop Entry]\nType=Application\nName=Code\nExec=code %F\n")
    _write_desktop(system, "hidden.desktop", "[Desktop Entry]\nType=Application\nName=Hidden\nExec=/bin/hidden\nNoDisplay=true\n")

    profile = build_pc_profile(
        desktop_dirs=[system, user],
        path_dirs=[],
        home=tmp_path,
        env={"XDG_SESSION_TYPE": "wayland"},
        flatpak_list_output=None,
    )

    names = {a.name for a in profile.desktop_apps}
    assert names == {"Spotify", "Code"}
    assert profile.session_type == "wayland"


def test_build_pc_profile_user_dir_overrides_system_duplicate(tmp_path):
    system = tmp_path / "system-apps"
    user = tmp_path / "user-apps"
    _write_desktop(system, "app.desktop", "[Desktop Entry]\nType=Application\nName=App\nExec=/usr/bin/app\n")
    _write_desktop(user, "app.desktop", "[Desktop Entry]\nType=Application\nName=App\nExec=/opt/custom/app\n")

    profile = build_pc_profile(
        desktop_dirs=[system, user],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert len(profile.desktop_apps) == 1
    assert profile.desktop_apps[0].exec_line == "/opt/custom/app"


def test_build_pc_profile_scans_injected_path_dirs_without_shelling_out(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "spotify").write_text("#!/bin/sh\n")
    (bindir / "spotify").chmod(0o755)
    (bindir / "not-executable").write_text("nope")
    (bindir / "a-directory").mkdir()

    profile = build_pc_profile(
        desktop_dirs=[],
        path_dirs=[bindir],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert "spotify" in profile.path_binaries
    assert "not-executable" not in profile.path_binaries
    assert "a-directory" not in profile.path_binaries


def test_build_pc_profile_only_keeps_existing_common_dirs(tmp_path):
    (tmp_path / "projects").mkdir()

    profile = build_pc_profile(
        desktop_dirs=[],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert str(tmp_path / "projects") in profile.common_dirs
    assert str(tmp_path / "Documents") not in profile.common_dirs


def test_build_pc_profile_detects_flatpak_apps_when_available(tmp_path):
    output = (
        "com.spotify.Client\tSpotify\n"
        "org.mozilla.firefox\tFirefox\n"
    )
    profile = build_pc_profile(
        desktop_dirs=[],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=output,
    )
    ids = {app.app_id for app in profile.flatpak_apps}
    assert ids == {"com.spotify.Client", "org.mozilla.firefox"}
    spotify = next(a for a in profile.flatpak_apps if a.app_id == "com.spotify.Client")
    assert spotify.name == "Spotify"


def test_build_pc_profile_tolerates_absent_flatpak(tmp_path):
    profile = build_pc_profile(
        desktop_dirs=[],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert profile.flatpak_apps == []


def test_build_pc_profile_defaults_session_type_when_env_missing(tmp_path):
    profile = build_pc_profile(
        desktop_dirs=[],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert profile.session_type == "unknown"


# --------------------------------------------------------------------------
# persistence
# --------------------------------------------------------------------------


def test_profile_round_trips_through_json(tmp_path):
    path = tmp_path / "nested" / "pc_profile.json"
    profile = PcProfile(
        desktop_apps=[DesktopApp(name="Spotify", exec_line="/usr/bin/spotify", no_display=False)],
        path_binaries=["spotify", "code"],
        common_dirs=[str(tmp_path / "projects")],
        session_type="x11",
    )
    write_pc_profile(profile, path)
    assert path.exists()

    loaded = load_pc_profile(path)
    assert loaded is not None
    assert loaded.session_type == "x11"
    assert loaded.path_binaries == ["spotify", "code"]
    assert loaded.desktop_apps[0].name == "Spotify"
    assert loaded.desktop_apps[0].exec_line == "/usr/bin/spotify"


def test_load_pc_profile_returns_none_when_absent(tmp_path):
    assert load_pc_profile(tmp_path / "missing.json") is None


def test_load_pc_profile_returns_none_on_corrupt_json(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not valid json", encoding="utf-8")
    assert load_pc_profile(path) is None


def test_default_profile_path_honours_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("THERA_PC_PROFILE_PATH", str(tmp_path / "custom.json"))
    assert default_profile_path() == tmp_path / "custom.json"


def test_default_profile_path_falls_back_to_home_thera(monkeypatch, tmp_path):
    monkeypatch.delenv("THERA_PC_PROFILE_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_profile_path() == tmp_path / ".thera" / "pc_profile.json"


def test_write_pc_profile_is_atomic_creates_parent(tmp_path):
    path = tmp_path / "deep" / "sub" / "profile.json"
    profile = PcProfile(desktop_apps=[], path_binaries=[], common_dirs=[], session_type="x11")
    write_pc_profile(profile, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["session_type"] == "x11"


# --------------------------------------------------------------------------
# Boot build (ADR-0002: rebuilt at boot, persisted)
# --------------------------------------------------------------------------


def test_boot_scans_writes_and_returns(tmp_path):
    """Boot = fresh scan + atomic write + return the profile."""
    written: dict[str, PcProfile] = {}

    def fake_builder() -> PcProfile:
        profile = PcProfile(session_type="x11", path_binaries=["firefox"])
        written["scanned"] = profile
        return profile

    path = tmp_path / ".thera" / "pc_profile.json"
    profile = boot_pc_profile(path=path, builder=fake_builder)

    assert profile is written["scanned"]
    assert load_pc_profile(path).session_type == "x11"


def test_boot_replaces_a_stale_or_corrupt_profile(tmp_path):
    """Boot rescan does not read the old file at all — it overwrites it
    (ADR-0006: the profile's lifetime is cleared by a boot rescan)."""
    path = tmp_path / ".thera" / "pc_profile.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")

    boot_pc_profile(path=path, builder=lambda: PcProfile(session_type="wayland"))

    profile = load_pc_profile(path)
    assert profile is not None
    assert profile.session_type == "wayland"


def test_boot_returns_the_profile_even_when_persistence_fails(tmp_path):
    """A failed save must not crash boot — the scan succeeded and the
    profile is still valid in memory (best-effort persistence)."""
    path = tmp_path / ".thera" / "pc_profile.json"
    path.mkdir(parents=True)  # a directory there blocks the atomic rename

    profile = boot_pc_profile(
        path=path, builder=lambda: PcProfile(session_type="x11")
    )

    assert profile.session_type == "x11"
    assert load_pc_profile(path) is None  # nothing usable was written


def test_failed_boot_write_leaves_no_tmp_litter(tmp_path):
    """Best-effort persistence must not leave a .tmp sibling behind."""
    path = tmp_path / ".thera" / "pc_profile.json"
    path.mkdir(parents=True)

    boot_pc_profile(path=path, builder=lambda: PcProfile(session_type="x11"))

    assert load_pc_profile(path) is None
    assert not (path.parent / "pc_profile.json.tmp").exists()


# --------------------------------------------------------------------------
# .desktop XDG precedence: a later NoDisplay file HIDES the earlier one
# --------------------------------------------------------------------------


def test_later_nodisplay_override_hides_system_entry(tmp_path):
    """The per-user override wins even when it hides the app.

    This is how desktop environments let users hide launchers: a same-name
    ``.desktop`` with ``NoDisplay=true`` outranks the system entry, so no
    shadowed hidden app may leak back into the profile.
    """
    system = tmp_path / "system-apps"
    user = tmp_path / "user-apps"
    _write_desktop(system, "app.desktop", "[Desktop Entry]\nType=Application\nName=App\nExec=/usr/bin/app\n")
    _write_desktop(user, "app.desktop", "[Desktop Entry]\nType=Application\nName=App\nExec=/usr/bin/app\nNoDisplay=true\n")

    profile = build_pc_profile(
        desktop_dirs=[system, user],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert profile.desktop_apps == []


def test_malformed_override_file_does_not_shadow_system_entry(tmp_path):
    """A non-parsable override is no launcher: the system entry survives.

    Only an explicit ``NoDisplay`` hides; a corrupt file claims nothing.
    """
    system = tmp_path / "system-apps"
    user = tmp_path / "user-apps"
    _write_desktop(system, "app.desktop", "[Desktop Entry]\nType=Application\nName=App\nExec=/usr/bin/app\n")
    user.mkdir(parents=True)
    (user / "app.desktop").write_text("[not a desktop entry at all]", encoding="utf-8")

    profile = build_pc_profile(
        desktop_dirs=[system, user],
        path_dirs=[],
        home=tmp_path,
        env={},
        flatpak_list_output=None,
    )
    assert [a.name for a in profile.desktop_apps] == ["App"]
