"""Settings store + ``rescan_pc`` tests (ticket 08, ADR-0002/0006).

Every test injects the settings file and the PC-profile file, so nothing here
reads or writes the real ``~/.thera``. The store has no time behaviour beyond
result timestamps; the clock is injected where a timestamp is asserted.
"""

from __future__ import annotations

import json
import logging

import pytest

from thera.memory.pc_profile import PcProfile, load_pc_profile
from thera.settings import (
    InputMode,
    SettingsStatus,
    SettingsStore,
    SettingsValues,
    VoiceVerbosity,
    default_settings_path,
)


def _store(tmp_path, path=None, **kwargs) -> SettingsStore:
    """A store whose settings *and* profile paths are both hermetic."""
    return SettingsStore(
        path if path is not None else tmp_path / "settings.json",
        profile_path=tmp_path / "pc_profile.json",
        **kwargs,
    )


def _write_json(path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


# --------------------------------------------------------------------------
# Defaults and typed round-trip
# --------------------------------------------------------------------------


def test_missing_file_loads_defaults_without_writing(tmp_path):
    path = tmp_path / "settings.json"
    store = _store(tmp_path, path)

    assert store.status is SettingsStatus.MISSING
    assert store.reason is None
    assert store.corrupt is False
    assert store.values == SettingsValues()

    # The ticket's pinned defaults.
    assert store.values.vision_toggle is False
    assert store.values.input_modes is InputMode.HOLD_TO_TALK
    assert store.values.vision_needed_popup_toggle is True
    assert store.values.voice_verbosity is VoiceVerbosity.SMART_ON_ERROR

    # A read is not a write: no first-run file is created behind the user's back.
    assert not path.exists()


def test_values_are_typed_enums_not_bare_strings(tmp_path):
    store = _store(tmp_path)
    assert isinstance(store.values.input_modes, InputMode)
    assert isinstance(store.values.voice_verbosity, VoiceVerbosity)


def test_settings_values_normalises_valid_enum_strings():
    values = SettingsValues(input_modes="wake-word", voice_verbosity="silent")
    assert values.input_modes is InputMode.WAKE_WORD
    assert values.voice_verbosity is VoiceVerbosity.SILENT


@pytest.mark.parametrize(
    "kwargs, needle",
    [
        ({"vision_toggle": 1}, "boolean"),
        ({"vision_needed_popup_toggle": "yes"}, "boolean"),
        ({"input_modes": "hold_to_talk"}, "hold-to-talk"),
        ({"voice_verbosity": "loud"}, "silent"),
    ],
)
def test_settings_values_rejects_untyped_construction(kwargs, needle):
    with pytest.raises(ValueError, match=needle):
        SettingsValues(**kwargs)


def test_round_trip_persists_all_seven_typed_fields(tmp_path):
    path = tmp_path / "settings.json"
    store = _store(tmp_path, path)

    assert store.set("vision_toggle", True).saved
    assert store.set("input_modes", InputMode.WAKE_WORD).saved
    assert store.set("vision_needed_popup_toggle", False).saved
    assert store.set("voice_verbosity", VoiceVerbosity.FULL_VOICE).saved
    assert store.set("prewarm_cdp", True).saved
    assert store.set("native_x11", True).saved
    assert store.set("voice_capture", True).saved

    reloaded = _store(tmp_path, path)
    assert reloaded.status is SettingsStatus.OK
    assert reloaded.reason is None
    assert reloaded.values == store.values

    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {
        "vision_toggle",
        "input_modes",
        "vision_needed_popup_toggle",
        "voice_verbosity",
        "prewarm_cdp",
        "native_x11",
        "voice_capture",
    }
    assert data["input_modes"] == "wake-word"
    assert data["voice_verbosity"] == "full-voice"
    assert data["voice_capture"] is True


def test_machine_risk_flags_default_off(tmp_path):
    """Prewarm + native X11 are machine-risk opt-ins (ticket 18): a wrong
    machine must never lose the spawn-fallback correctness, so the defaults
    are off and reloaded files without the keys stay off."""
    fresh = _store(tmp_path)
    assert fresh.values.prewarm_cdp is False
    assert fresh.values.native_x11 is False

    _write_json(
        tmp_path / "settings.json",
        {"vision_toggle": True},  # an older file that predates the flags
    )
    reloaded = _store(tmp_path)
    assert reloaded.status is SettingsStatus.OK
    assert reloaded.values.prewarm_cdp is False
    assert reloaded.values.native_x11 is False


def test_machine_risk_flags_reject_non_boolean_values(tmp_path):
    store = _store(tmp_path)
    assert store.set("prewarm_cdp", "on").saved is False
    assert store.values.prewarm_cdp is False
    assert store.set("native_x11", 1).saved is False
    assert store.values.native_x11 is False


def test_voice_capture_flag_defaults_off_and_is_strictly_boolean(tmp_path):
    """The ticket-19 voice flag follows the same conservative pattern as the
    machine-risk flags: off when absent from the file, and a wrong-typed
    value in the file makes the file corrupt with the field named (A3)."""
    fresh = _store(tmp_path)
    assert fresh.values.voice_capture is False

    store = _store(tmp_path)
    assert store.set("voice_capture", "on").saved is False
    assert store.values.voice_capture is False

    # An older settings file that predates the flag loads fine, flag off.
    _write_json(tmp_path / "elsewhere.json", {"vision_toggle": True})
    reloaded = _store(tmp_path, tmp_path / "elsewhere.json")
    assert reloaded.status is SettingsStatus.OK
    assert reloaded.values.voice_capture is False

    # And a wrong-typed value inside the file is corruption, never coercion.
    _write_json(
        tmp_path / "bad.json",
        {"voice_capture": "yes"},
    )
    corrupt = _store(tmp_path, tmp_path / "bad.json")
    assert corrupt.corrupt is True
    assert "voice_capture" in (corrupt.reason or "")


def test_partial_file_defaults_only_the_absent_fields(tmp_path):
    path = tmp_path / "settings.json"
    _write_json(path, {"vision_toggle": True})

    store = _store(tmp_path, path)
    assert store.status is SettingsStatus.OK
    assert store.values.vision_toggle is True
    assert store.values.input_modes is InputMode.HOLD_TO_TALK
    assert store.values.vision_needed_popup_toggle is True
    assert store.values.voice_verbosity is VoiceVerbosity.SMART_ON_ERROR


def test_save_creates_missing_parent_directories(tmp_path):
    path = tmp_path / "deep" / "nested" / "settings.json"
    store = _store(tmp_path, path)

    result = store.set("vision_toggle", True)

    assert result.saved is True
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["vision_toggle"] is True


def test_save_result_uses_injected_clock(tmp_path):
    store = _store(tmp_path, clock=lambda: 12.5)
    result = store.set("vision_toggle", True)
    assert result.saved is True
    assert result.saved_at == 12.5


# --------------------------------------------------------------------------
# Typed input: constructors fail loud; setter data degrades with a reason
# --------------------------------------------------------------------------


def test_set_rejects_wrong_types_and_values(tmp_path):
    path = tmp_path / "settings.json"
    store = _store(tmp_path, path)

    for field, value, needle in [
        ("vision_toggle", "yes", "boolean"),
        ("vision_toggle", 1, "boolean"),
        ("vision_needed_popup_toggle", None, "boolean"),
        ("input_modes", "hold_to_talk", "hold-to-talk"),
        ("input_modes", 3, "hold-to-talk"),
        ("voice_verbosity", "loud", "silent"),
        ("voice_verbosity", True, "silent"),
    ]:
        result = store.set(field, value)
        assert result.saved is False
        assert result.reason is not None
        assert "invalid setting update" in result.reason
        assert needle in result.reason

    assert store.values == SettingsValues()
    assert not path.exists()


def test_set_rejects_unknown_field(tmp_path):
    store = _store(tmp_path)
    result = store.set("rescan_pc", True)
    assert result.saved is False
    assert result.reason is not None
    assert "unknown setting field" in result.reason
    # The rejected name is caller input and is never echoed: it could be a
    # key pasted into the wrong place.
    assert "rescan_pc" not in result.reason


def test_invalid_value_is_never_echoed_in_the_reason(tmp_path):
    store = _store(tmp_path)
    result = store.set("input_modes", "sk-live-pasted-secret")
    assert result.saved is False
    assert result.reason is not None
    assert "input_modes" in result.reason
    assert "sk-live-pasted-secret" not in result.reason


def test_invalid_set_does_not_touch_an_existing_valid_file(tmp_path):
    path = tmp_path / "settings.json"
    _write_json(path, {"vision_toggle": True})
    before = path.read_text(encoding="utf-8")
    store = _store(tmp_path, path)

    result = store.set("vision_toggle", "yes")

    assert result.saved is False
    assert path.read_text(encoding="utf-8") == before
    assert store.values.vision_toggle is True


def test_update_validates_everything_before_changing_anything(tmp_path):
    path = tmp_path / "settings.json"
    store = _store(tmp_path, path)

    result = store.update(vision_toggle=True, input_modes="bogus")
    assert result.saved is False
    assert result.reason is not None
    assert "hold-to-talk" in result.reason
    assert store.values == SettingsValues()
    assert not path.exists()

    result = store.update(vision_toggle=True, nope=1)
    assert result.saved is False
    assert result.reason is not None
    assert "unknown setting" in result.reason
    assert store.values == SettingsValues()
    assert not path.exists()


def test_constructor_rejects_misuse(tmp_path):
    with pytest.raises(ValueError, match="path"):
        SettingsStore(123)
    with pytest.raises(ValueError, match="path"):
        SettingsStore("")
    with pytest.raises(ValueError, match="clock"):
        SettingsStore(
            tmp_path / "settings.json",
            clock=None,
            profile_path=tmp_path / "pc_profile.json",
        )
    with pytest.raises(ValueError, match="profile_builder"):
        SettingsStore(
            tmp_path / "settings.json",
            profile_path=tmp_path / "pc_profile.json",
            profile_builder="not callable",
        )


# --------------------------------------------------------------------------
# Corrupt / unreadable data claims nothing, with a clear signal + reason
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, needle",
    [
        ("{not valid json", "not valid JSON"),
        ("[]", "JSON object"),
        ('"just a string"', "JSON object"),
        ('{"vision_toggle": 1}', "boolean"),
        ('{"vision_toggle": "true"}', "boolean"),
        ('{"vision_needed_popup_toggle": null}', "boolean"),
        ('{"input_modes": "push-to-talk"}', "hold-to-talk"),
        ('{"voice_verbosity": "loud"}', "silent"),
        ('{"voice_verbosity": 3}', "silent"),
    ],
)
def test_corrupt_file_yields_a_clear_corrupt_signal(tmp_path, raw, needle):
    path = tmp_path / "settings.json"
    path.write_text(raw, encoding="utf-8")

    store = _store(tmp_path, path)

    assert store.status is SettingsStatus.CORRUPT
    assert store.corrupt is True
    assert store.reason is not None
    assert needle in store.reason
    # Corrupt data claims nothing: no field is read out of the file.
    assert store.values == SettingsValues()
    assert store.unknown_keys == ()


def test_corrupt_file_is_logged_not_silent(tmp_path, caplog):
    path = tmp_path / "settings.json"
    path.write_text("{not valid json", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="thera.settings"):
        _store(tmp_path, path)

    assert any("not valid JSON" in record.message for record in caplog.records)


def test_invalid_utf8_is_corrupt_not_a_read_crash(tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xff\xfe{\x00}\x00")  # not UTF-8

    store = _store(tmp_path, path)

    assert store.status is SettingsStatus.CORRUPT
    assert store.reason is not None
    assert "not valid UTF-8" in store.reason
    assert store.values == SettingsValues()


def test_deeply_nested_json_is_corrupt_not_a_recursion_crash(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("[" * 20_000 + "]" * 20_000, encoding="utf-8")

    store = _store(tmp_path, path)

    assert store.status is SettingsStatus.CORRUPT
    assert store.reason is not None
    assert "too deeply nested" in store.reason
    assert store.values == SettingsValues()


def test_corrupt_file_is_not_overwritten_by_a_normal_save(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not valid json", encoding="utf-8")
    before = path.read_text(encoding="utf-8")
    store = _store(tmp_path, path)

    result = store.set("vision_toggle", True)

    assert result.saved is False
    assert "corrupt" in result.reason.lower()
    assert path.read_text(encoding="utf-8") == before
    # The in-memory value still changes; the app keeps running on it.
    assert store.values.vision_toggle is True


def test_force_is_the_explicit_way_to_replace_a_corrupt_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not valid json", encoding="utf-8")
    store = _store(tmp_path, path)

    result = store.save(force=True)

    assert result.saved is True
    assert store.status is SettingsStatus.OK
    assert store.corrupt is False
    # The valid file now holds the documented defaults.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["vision_toggle"] is False
    assert data["input_modes"] == "hold-to-talk"


def test_unreadable_path_degrades_with_a_reason(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()  # a directory where a file is expected

    store = _store(tmp_path, path)

    assert store.status is SettingsStatus.UNREADABLE
    assert store.corrupt is True
    assert store.reason is not None
    assert "could not read settings" in store.reason
    assert store.values == SettingsValues()


def test_corrupt_property_covers_corrupt_and_unreadable_statuses(tmp_path):
    missing = _store(tmp_path, tmp_path / "missing.json")
    assert missing.status is SettingsStatus.MISSING
    assert missing.corrupt is False

    valid_path = tmp_path / "valid.json"
    _write_json(valid_path, {"vision_toggle": True})
    valid = _store(tmp_path, valid_path)
    assert valid.status is SettingsStatus.OK
    assert valid.corrupt is False

    corrupt_path = tmp_path / "corrupt.json"
    corrupt_path.write_text("{not valid json", encoding="utf-8")
    corrupt = _store(tmp_path, corrupt_path)
    assert corrupt.status is SettingsStatus.CORRUPT
    assert corrupt.corrupt is True

    unreadable_path = tmp_path / "unreadable.json"
    unreadable_path.mkdir()
    unreadable = _store(tmp_path, unreadable_path)
    assert unreadable.status is SettingsStatus.UNREADABLE
    assert unreadable.corrupt is True


# --------------------------------------------------------------------------
# Unknown keys: kept + warned, never silently absorbed
# --------------------------------------------------------------------------


def test_unknown_keys_are_kept_warned_and_reemitted(tmp_path, caplog):
    path = tmp_path / "settings.json"
    _write_json(
        path,
        {
            "vision_toggle": True,
            "future_knob": {"nested": [1, 2]},
            "rescan_pc": True,
        },
    )

    with caplog.at_level(logging.WARNING, logger="thera.settings"):
        store = _store(tmp_path, path)

    assert store.status is SettingsStatus.OK
    assert store.unknown_keys == ("future_knob", "rescan_pc")
    assert any("future_knob" in warning for warning in store.warnings)
    assert any("future_knob" in record.message for record in caplog.records)

    result = store.set("voice_verbosity", VoiceVerbosity.FULL_VOICE)
    assert result.saved is True

    data = json.loads(path.read_text(encoding="utf-8"))
    # Unknown data survives a save verbatim — including non-scalar values.
    assert data["future_knob"] == {"nested": [1, 2]}
    # ``rescan_pc`` is an action, never a managed flag, so it stays unknown.
    assert data["rescan_pc"] is True
    assert data["voice_verbosity"] == "full-voice"


# --------------------------------------------------------------------------
# Save path failure: best-effort, no crash, actionable reason
# --------------------------------------------------------------------------


def test_unreadable_file_is_not_overwritten_by_a_normal_save(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()
    store = _store(tmp_path, path)

    result = store.set("vision_toggle", True)

    assert result.saved is False
    assert result.reason is not None
    assert "refusing to overwrite unreadable settings" in result.reason
    # The app path continues with the in-memory value.
    assert store.values.vision_toggle is True
    assert path.is_dir()
    assert list(tmp_path.glob(".*.tmp")) == []


def test_force_write_failure_for_an_unreadable_path_degrades(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()
    store = _store(tmp_path, path)

    result = store.save(force=True)

    assert result.saved is False
    assert result.reason is not None
    assert "could not write settings" in result.reason
    assert str(path) in result.reason
    assert list(tmp_path.glob(".*.tmp")) == []


def test_deleting_a_corrupt_file_unblocks_a_later_save(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{not valid json", encoding="utf-8")
    store = _store(tmp_path, path)
    assert store.set("vision_toggle", True).saved is False
    assert path.exists()

    path.unlink()
    result = store.save()

    assert result.saved is True
    assert store.status is SettingsStatus.OK
    assert store.corrupt is False
    # The in-memory update that was refused while the file existed is written.
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["vision_toggle"] is True


def test_deleting_an_unreadable_path_unblocks_a_later_save(tmp_path):
    path = tmp_path / "settings.json"
    path.mkdir()
    store = _store(tmp_path, path)
    assert store.save().saved is False

    path.rmdir()
    result = store.save()

    assert result.saved is True
    assert store.status is SettingsStatus.OK
    assert store.corrupt is False
    assert path.is_file()


def test_save_failure_when_parent_becomes_a_file_does_not_crash(tmp_path):
    parent = tmp_path / "sub"
    parent.mkdir()
    path = parent / "settings.json"
    store = _store(tmp_path, path)
    assert store.status is SettingsStatus.MISSING

    # The load succeeded (missing file); the machine changes mid-session.
    parent.rmdir()
    parent.write_text("not a directory", encoding="utf-8")

    result = store.set("vision_toggle", True)

    assert result.saved is False
    assert result.reason is not None
    assert "could not write settings" in result.reason
    assert store.values.vision_toggle is True
    assert list(tmp_path.glob(".*.tmp")) == []


def test_save_failure_is_logged(tmp_path, caplog):
    parent = tmp_path / "sub"
    parent.mkdir()
    path = parent / "settings.json"
    store = _store(tmp_path, path)
    parent.rmdir()
    parent.write_text("not a directory", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="thera.settings"):
        store.set("vision_toggle", True)

    assert any("could not write settings" in record.message for record in caplog.records)


def test_save_failure_does_not_rewrite_the_load_reason(tmp_path):
    """``status``/``reason`` describe the load; write errors are per-call."""
    path = tmp_path / "settings.json"
    path.mkdir()  # unreadable
    store = _store(tmp_path, path)
    load_reason = store.reason
    assert load_reason is not None

    result = store.set("vision_toggle", True)

    assert result.saved is False
    assert result.reason is not None
    assert result.reason != load_reason
    assert store.reason == load_reason


# --------------------------------------------------------------------------
# ``rescan_pc``: fresh write-only rebuild through ticket-04 machinery
# --------------------------------------------------------------------------


def test_rescan_rebuilds_and_persists_the_pc_profile(tmp_path):
    profile_path = tmp_path / "pc_profile.json"
    scanned: list[PcProfile] = []

    def builder() -> PcProfile:
        profile = PcProfile(
            session_type="x11",
            path_binaries=["firefox"],
            generated_at=1.0,
        )
        scanned.append(profile)
        return profile

    store = SettingsStore(
        tmp_path / "settings.json",
        profile_path=profile_path,
        profile_builder=builder,
        clock=lambda: 99.0,
    )

    result = store.rescan_pc()

    assert result.saved is True
    assert result.reason is None
    assert result.profile is scanned[0]
    assert result.profile_path == profile_path
    assert result.requested_at == 99.0

    loaded = load_pc_profile(profile_path)
    assert loaded is not None
    assert loaded.session_type == "x11"
    assert loaded.path_binaries == ["firefox"]


def test_rescan_scans_fresh_instead_of_diffing_or_merging_stale_profile(tmp_path):
    """ADR-0002's "diffed thereafter" is not implemented; rescan is write-only."""
    profile_path = tmp_path / "pc_profile.json"
    _write_json(
        profile_path,
        {"session_type": "stale", "path_binaries": ["old", "also-old"]},
    )

    store = SettingsStore(
        tmp_path / "settings.json",
        profile_path=profile_path,
        profile_builder=lambda: PcProfile(
            session_type="wayland", path_binaries=["new"], generated_at=2.0
        ),
    )

    store.rescan_pc()

    loaded = load_pc_profile(profile_path)
    assert loaded is not None
    assert loaded.session_type == "wayland"
    assert loaded.path_binaries == ["new"]


def test_rescan_scans_every_time_it_is_triggered(tmp_path):
    calls = {"count": 0}

    def builder() -> PcProfile:
        calls["count"] += 1
        return PcProfile(generated_at=float(calls["count"]))

    store = SettingsStore(
        tmp_path / "settings.json",
        profile_path=tmp_path / "pc_profile.json",
        profile_builder=builder,
    )

    store.rescan_pc()
    store.rescan_pc()

    assert calls["count"] == 2


def test_rescan_still_returns_the_profile_when_persistence_fails(tmp_path):
    profile_path = tmp_path / "pc_profile.json"
    profile_path.mkdir()  # blocks ticket 04's atomic replace
    store = SettingsStore(
        tmp_path / "settings.json",
        profile_path=profile_path,
        profile_builder=lambda: PcProfile(session_type="x11"),
    )

    result = store.rescan_pc()

    assert result.saved is False
    assert result.reason is not None
    assert "could not be written" in result.reason
    assert str(profile_path) in result.reason
    assert result.profile.session_type == "x11"
    assert not (tmp_path / "pc_profile.json.tmp").exists()


def test_rescan_is_an_action_not_a_stored_setting(tmp_path):
    settings_path = tmp_path / "settings.json"
    store = SettingsStore(
        settings_path,
        profile_path=tmp_path / "pc_profile.json",
        profile_builder=lambda: PcProfile(session_type="x11"),
    )
    assert store.set("vision_toggle", True).saved
    before = settings_path.read_text(encoding="utf-8")

    store.rescan_pc()

    assert settings_path.read_text(encoding="utf-8") == before
    assert "rescan_pc" not in json.loads(before)


# --------------------------------------------------------------------------
# Default path resolution (mirrors ticket 04's env-override pattern)
# --------------------------------------------------------------------------


def test_default_settings_path_honours_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("THERA_SETTINGS_PATH", str(tmp_path / "custom.json"))
    assert default_settings_path() == tmp_path / "custom.json"


def test_default_settings_path_falls_back_to_home_thera(monkeypatch, tmp_path):
    monkeypatch.delenv("THERA_SETTINGS_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_settings_path() == tmp_path / ".thera" / "settings.json"


def test_store_uses_the_env_override_for_its_path(monkeypatch, tmp_path):
    monkeypatch.setenv("THERA_SETTINGS_PATH", str(tmp_path / "custom.json"))
    store = SettingsStore(
        profile_path=tmp_path / "pc_profile.json",
        profile_builder=lambda: PcProfile(session_type="x11"),
    )
    assert store.path == tmp_path / "custom.json"


def test_rescan_uses_the_ticket04_profile_env_override(monkeypatch, tmp_path):
    profile_path = tmp_path / "custom-pc-profile.json"
    monkeypatch.setenv("THERA_PC_PROFILE_PATH", str(profile_path))
    store = SettingsStore(
        tmp_path / "settings.json",
        profile_builder=lambda: PcProfile(session_type="x11"),
    )

    result = store.rescan_pc()

    assert result.profile_path == profile_path
    assert result.saved is True
    assert load_pc_profile(profile_path) is not None
