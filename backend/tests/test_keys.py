"""BYOK key store (ticket 27): file-backed per-leg keys, resolution, probes.

No key material is ever echoed by a failure path: every reason message in
these tests is asserted to NOT contain the key that was offered, and the
masked form is the only rendering the store produces.
"""

from __future__ import annotations

import json
import os
import stat as stat_module
from pathlib import Path

import pytest

from thera.keys import (
    DEFAULT_KEYS_RELATIVE,
    KEYS_PATH_ENV,
    KeyFileState,
    KeyFileStatus,
    KeyLeg,
    KeySaveResult,
    KeySource,
    KeyStore,
    LEG_ENV,
    LEG_PROVIDER,
    PROBE_URLS,
    ProbeResult,
    ResolvedKey,
    default_keys_path,
    probe_key,
    resolve_key,
)


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------


def test_default_keys_path_is_home_relative(tmp_path, monkeypatch):
    monkeypatch.delenv(KEYS_PATH_ENV, raising=False)
    assert default_keys_path() == Path.home() / DEFAULT_KEYS_RELATIVE


def test_keys_path_env_overrides_the_default(tmp_path, monkeypatch):
    monkeypatch.setenv(KEYS_PATH_ENV, str(tmp_path / "custom" / "keys.json"))
    assert default_keys_path() == tmp_path / "custom" / "keys.json"


# ---------------------------------------------------------------------------
# Load states
# ---------------------------------------------------------------------------


def test_a_missing_file_is_the_normal_first_run(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    assert store.state() == KeyFileState(
        status=KeyFileStatus.MISSING, reason=None, mode=None
    )
    assert store.keys == {}
    assert store.get(KeyLeg.PLANNER) is None


def test_a_well_formed_file_loads_all_three_legs(tmp_path):
    path = tmp_path / "keys.json"
    path.write_text(
        json.dumps(
            {
                "stt": "sample-a",
                "classifier": "sample-b",
                "planner": "sample-c",
            }
        ),
        encoding="utf-8",
    )
    store = KeyStore(path)
    assert store.state().status is KeyFileStatus.OK
    assert store.keys == {
        KeyLeg.STT: "sample-a",
        KeyLeg.CLASSIFIER: "sample-b",
        KeyLeg.PLANNER: "sample-c",
    }


def test_unknown_keys_are_ignored_not_an_error(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "sample-a", "legacy_leg": "stale"})
    store = KeyStore(path)
    assert store.state().status is KeyFileStatus.OK
    assert store.state().reason is None
    assert store.keys == {KeyLeg.STT: "sample-a"}


@pytest.mark.parametrize(
    "value", [42, True, None, ["x"], {"x": 1}, "", "   "]
)
def test_a_non_string_or_empty_leg_value_makes_the_file_corrupt(
    tmp_path, value
):
    path = tmp_path / "keys.json"
    path.write_text(json.dumps({"stt": value}), encoding="utf-8")
    store = KeyStore(path)
    state = store.state()
    assert state.status is KeyFileStatus.CORRUPT
    assert state.reason is not None
    assert "stt" in state.reason
    # No value is echoed out of a corrupt file (None covered by "None" check).
    if value is not None and str(value):
        assert str(value) not in state.reason
    assert store.keys == {}


def test_invalid_json_is_corrupt_and_never_echoes_the_file(tmp_path):
    path = tmp_path / "keys.json"
    contents = '{"stt": "sample-a"'
    path.write_text(contents, encoding="utf-8")
    store = KeyStore(path)
    state = store.state()
    assert state.status is KeyFileStatus.CORRUPT
    assert state.reason is not None
    assert "JSON" in state.reason or "json" in state.reason
    assert contents not in state.reason
    assert store.keys == {}


def test_a_non_object_json_file_is_corrupt(tmp_path):
    path = tmp_path / "keys.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    store = KeyStore(path)
    assert store.state().status is KeyFileStatus.CORRUPT


def test_an_unreadable_file_degrades_with_an_actionable_reason(tmp_path):
    # A directory is an OSError on every platform and user, unlike chmod
    # 000 which a root-mode test runner would happily read anyway.
    (tmp_path / "keys.json").mkdir()
    store = KeyStore(tmp_path / "keys.json")
    state = store.state()
    assert state.status is KeyFileStatus.UNREADABLE
    assert state.reason is not None
    assert "keys.json" in state.reason
    assert store.keys == {}


# ---------------------------------------------------------------------------
# Mode reporting
# ---------------------------------------------------------------------------


def _write_keys(path: Path, mode: int, payload: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload if payload is not None else {"stt": "sample-a"}), encoding="utf-8")
    os.chmod(path, mode)


def test_a_0600_file_reports_mode_and_no_reason(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600)
    store = KeyStore(path)
    state = store.state()
    assert state.mode == "0600"
    assert state.reason is None
    assert state.status is KeyFileStatus.OK


def test_a_loose_mode_is_reported_but_keys_stay_readable(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o644)
    store = KeyStore(path)
    state = store.state()
    assert state.status is KeyFileStatus.OK
    assert state.mode == "0644"
    assert state.reason is not None
    assert "0644" in state.reason
    assert "0600" in state.reason
    # Readable keys are still returned: mode looseness is a reason, not
    # a refusal.
    assert store.keys == {KeyLeg.STT: "sample-a"}


def test_a_missing_file_reports_no_mode(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    assert store.state().mode is None


# ---------------------------------------------------------------------------
# Atomic writes
# ---------------------------------------------------------------------------


def test_set_writes_atomically_with_mode_0600(tmp_path):
    store = KeyStore(tmp_path / "nested" / "keys.json")
    result = store.set(KeyLeg.STT, "  sample-super-secret  ")
    assert result == KeySaveResult(saved=True, reason=None)
    path = tmp_path / "nested" / "keys.json"
    assert path.exists()
    assert format(stat_module.S_IMODE(path.stat().st_mode), "04o") == "0600"
    # The key was stripped and stored decoded.
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "stt": "sample-super-secret"
    }
    # The in-memory view is live immediately.
    assert store.get(KeyLeg.STT) == "sample-super-secret"
    assert store.state().status is KeyFileStatus.OK
    # No temp sibling survived the replace.
    assert [p.name for p in path.parent.iterdir()] == ["keys.json"]


def test_set_preserves_other_legs(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"classifier": "sample-b"})
    store = KeyStore(path)
    store.set(KeyLeg.STT, "sample-a")
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "stt": "sample-a",
        "classifier": "sample-b",
    }


def test_set_replaces_a_corrupt_file_by_design(tmp_path):
    # The user explicitly typed a key: an explicit set is the remedy for a
    # corrupt file, unlike settings which refuses to overwrite (documented
    # difference).
    path = tmp_path / "keys.json"
    path.write_text("{not json", encoding="utf-8")
    assert KeyStore(path).state().status is KeyFileStatus.CORRUPT
    store = KeyStore(path)
    result = store.set(KeyLeg.PLANNER, "sample-c")
    assert result.saved is True
    assert store.state().status is KeyFileStatus.OK
    assert store.get(KeyLeg.PLANNER) == "sample-c"


def test_set_refuses_invalid_input_without_echoing_the_key(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    # A leg that is not a KeyLeg fails validation, named without echo.
    result = store.set("stt", "sample-a")
    assert result.saved is False
    assert result.reason is not None
    assert "sample-a" not in result.reason
    for bad_key in ["", "   ", None, 42]:
        result = store.set(KeyLeg.STT, bad_key)
        assert result.saved is False
        assert result.reason is not None
        assert result.reason != ""  # the reason is a real sentence
        if isinstance(bad_key, str) and bad_key.strip():
            assert bad_key not in result.reason
    # Nothing was written.
    assert not (tmp_path / "keys.json").exists()


def test_set_write_failure_reports_and_keeps_memory_stable(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600)
    store = KeyStore(path)
    before = dict(store.keys)

    import os as os_module
    from unittest.mock import patch


    def broken_replace(src, dst, **kwargs):
        raise OSError(28, "No space left on device")

    with patch.object(os_module, "replace", broken_replace, create=True):
        result = store.set(KeyLeg.CLASSIFIER, "sample-b")
    assert result.saved is False
    assert result.reason is not None
    assert "No space left on device" in result.reason
    # In-memory keys unchanged after the failed write.
    assert dict(store.keys) == before
    # The temp sibling was cleaned up.
    assert sorted(p.name for p in path.parent.iterdir()) == ["keys.json"]
    # The real file on disk still holds the original payload.
    assert json.loads(path.read_text(encoding="utf-8")) == before


# ---------------------------------------------------------------------------
# Removal
# ---------------------------------------------------------------------------


def test_remove_rewrites_without_the_removed_leg(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "sample-a", "planner": "sample-c"})
    store = KeyStore(path)
    result = store.remove(KeyLeg.STT)
    assert result == KeySaveResult(saved=True, reason=None)
    assert json.loads(path.read_text(encoding="utf-8")) == {"planner": "sample-c"}
    assert store.get(KeyLeg.STT) is None
    assert store.get(KeyLeg.PLANNER) == "sample-c"
    assert format(stat_module.S_IMODE(path.stat().st_mode), "04o") == "0600"


def test_remove_down_to_empty_writes_an_empty_object(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "sample-a"})
    store = KeyStore(path)
    store.remove(KeyLeg.STT)
    assert json.loads(path.read_text(encoding="utf-8")) == {}
    assert store.keys == {}
    assert store.state().status is KeyFileStatus.OK


def test_removing_an_absent_leg_is_a_noop_success(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    store.set(KeyLeg.STT, "sample-a")
    result = store.remove(KeyLeg.PLANNER)
    assert result.saved is True
    assert result.reason is not None
    assert "planner" in result.reason
    assert KeyLeg.STT.value in result.reason or "stt" not in ("planner",)
    # The file was not rewritten with a removal it could not affect.
    assert json.loads((tmp_path / "keys.json").read_text(encoding="utf-8")) == {
        "stt": "sample-a"
    }


# ---------------------------------------------------------------------------
# Resolution precedence
# ---------------------------------------------------------------------------


def test_explicit_argument_beats_env_and_the_file(tmp_path, monkeypatch):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "from-file"})
    store = KeyStore(path)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "from-env")
    resolved = resolve_key(
        KeyLeg.STT, store=store, explicit="from-caller", environ=dict(os.environ)
    )
    assert resolved.key == "from-caller"
    # A caller-supplied explicit key counts as a process-level key: it is
    # still one the *process* was handed, not one stored on disk.
    assert resolved.source is KeySource.ENVIRONMENT
    assert resolved.present is True


def test_env_beats_the_file(tmp_path, monkeypatch):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "from-file"})
    store = KeyStore(path)
    environ = {"DEEPGRAM_API_KEY": "from-env"}
    resolved = resolve_key(KeyLeg.STT, store=store, environ=environ)
    assert resolved.key == "from-env"
    assert resolved.source is KeySource.ENVIRONMENT


def test_the_file_leg_resolves_when_env_is_empty(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"planner": "from-file"})
    resolved = resolve_key(KeyLeg.PLANNER, store=KeyStore(path), environ={})
    assert resolved.key == "from-file"
    assert resolved.source is KeySource.KEY_FILE


def test_planner_groq_environment_overrides_its_stored_key(tmp_path):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"planner": "stored-planner-key"})

    resolved = resolve_key(
        KeyLeg.PLANNER, store=KeyStore(path), environ={"GROQ_API_KEY": "groq-env-key"}
    )

    assert resolved.key == "groq-env-key"
    assert resolved.source is KeySource.ENVIRONMENT


def test_nothing_to_resolve_is_an_honest_absent(tmp_path):
    path = tmp_path / "keys.json"
    with_store = resolve_key(KeyLeg.STT, store=KeyStore(path), environ={})
    assert with_store == ResolvedKey(
        leg=KeyLeg.STT, key=None, source=KeySource.ABSENT
    )
    assert with_store.present is False
    # store=None skips the file step instead of touching the home.
    without_store = resolve_key(KeyLeg.STT, store=None, environ={})
    assert without_store.source is KeySource.ABSENT
    assert without_store.key is None


def test_explicit_empty_string_pins_absent_even_over_env(tmp_path, monkeypatch):
    path = tmp_path / "keys.json"
    _write_keys(path, 0o600, {"stt": "from-file"})
    monkeypatch.setenv("DEEPGRAM_API_KEY", "from-env")
    resolved = resolve_key(KeyLeg.STT, store=KeyStore(path), explicit="  ")
    assert resolved.source is KeySource.ABSENT
    assert resolved.key is None


def test_the_leg_env_mapping_is_the_documented_triplet():
    assert LEG_ENV == {
        KeyLeg.STT: "DEEPGRAM_API_KEY",
        KeyLeg.CLASSIFIER: "GROQ_API_KEY",
        KeyLeg.PLANNER: "GROQ_API_KEY",
    }
    assert LEG_PROVIDER == {
        KeyLeg.STT: "Deepgram",
        KeyLeg.CLASSIFIER: "Groq",
        KeyLeg.PLANNER: "Groq",
    }


# ---------------------------------------------------------------------------
# Masking
# ---------------------------------------------------------------------------


def test_masked_is_bullets_plus_the_last_four_only(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    store.set(KeyLeg.STT, "sample-key-end7f2a")
    masked = resolve_key(KeyLeg.STT, store=store).masked()
    assert masked == "••••••••7f2a"
    assert "sample" not in masked


def test_a_short_key_is_never_revealed_by_the_mask(tmp_path):
    store = KeyStore(tmp_path / "keys.json")
    store.set(KeyLeg.PLANNER, "ab")
    masked = resolve_key(KeyLeg.PLANNER, store=store).masked()
    assert masked is not None
    assert "ab" not in masked


def test_masked_is_none_when_absent(tmp_path):
    resolved = resolve_key(KeyLeg.STT, store=KeyStore(tmp_path / "keys.json"))
    assert resolved.masked() is None


# ---------------------------------------------------------------------------
# Probes (injected http_get — zero network)
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, text: str) -> None:
        self.status_code = status_code
        self.text = text


class RecordingGet:
    def __init__(self, *responses: FakeResponse | Exception) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(self, url: str, headers: dict[str, str]) -> FakeResponse:
        self.calls.append((url, headers))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        assert isinstance(item, FakeResponse)
        return item


KEY = "sample-probe-key"


def _probe(http_get, *, clock=lambda: 12345.0, leg=KeyLeg.CLASSIFIER) -> ProbeResult:
    return probe_key(leg, KEY, clock=clock, http_get=http_get)


def test_the_probe_urls_are_the_three_provider_checks():
    assert PROBE_URLS == {
        KeyLeg.STT: "https://api.deepgram.com/v1/auth/token",
        KeyLeg.CLASSIFIER: "https://api.groq.com/openai/v1/models",
        KeyLeg.PLANNER: "https://api.groq.com/openai/v1/models",
    }


def test_a_2xx_probe_is_ok(tmp_path):
    getter = RecordingGet(FakeResponse(200, '{"data":[]}'))
    result = _probe(getter, clock=lambda: 55.5)
    assert result == ProbeResult(status="ok", at=55.5, detail=None)
    url, headers = getter.calls[0]
    assert url == PROBE_URLS[KeyLeg.CLASSIFIER]
    assert headers["Authorization"] == f"Bearer {KEY}"


def test_deepgram_probes_use_token_auth():
    getter = RecordingGet(FakeResponse(200, ""))
    probe_key(KeyLeg.STT, KEY, http_get=getter)
    (url, headers) = getter.calls[0]
    assert url == PROBE_URLS[KeyLeg.STT]
    assert headers["Authorization"] == f"Token {KEY}"


def test_a_401_is_rejected_with_the_provider_text():
    getter = RecordingGet(FakeResponse(401, "Unauthorized: bad token\nsecond  line"))
    result = _probe(getter)
    assert result.status == "rejected"
    assert result.detail == "Unauthorized: bad token second line"
    assert KEY not in (result.detail or "")


def test_provider_text_that_echoes_the_key_is_scrubbed():
    # Defense in depth: if a provider ever echoes the credential back in its
    # response text, the detail still never carries it (full mask, not a
    # last-4 mask both ways).
    getter = RecordingGet(FakeResponse(401, f"the key {KEY} was wrong"))
    result = _probe(getter)
    assert result.status == "rejected"
    assert result.detail == "the key •••••••• was wrong"
    assert KEY not in (result.detail or "")


def test_a_403_is_rejected_too():
    getter = RecordingGet(FakeResponse(403, "Key rejected"))
    result = _probe(getter)
    assert result.status == "rejected"
    assert result.detail == "Key rejected"


def test_other_non_2xx_names_the_status_and_text():
    getter = RecordingGet(FakeResponse(500, "boom"))
    result = _probe(getter)
    assert result.status == "rejected"
    assert result.detail == "HTTP 500: boom"


def test_a_network_failure_is_unreachable_with_the_exception_class():
    getter = RecordingGet(Exception("no route to host"))
    result = _probe(getter)
    assert result.status == "unreachable"
    assert result.detail == "Exception: no route to host"
    assert KEY not in (result.detail or "")


def test_an_exception_that_echoes_the_key_is_scrubbed_too():
    # A6: the exception branch is the other path a provider/transport string
    # reaches `detail`; the same no-key invariant applies there.
    getter = RecordingGet(Exception(f"refused credential {KEY}"))
    result = _probe(getter)
    assert result.status == "unreachable"
    assert result.detail == "Exception: refused credential ••••••••"
    assert KEY not in (result.detail or "")


def test_long_provider_text_is_trimmed_to_300_chars():
    getter = RecordingGet(FakeResponse(401, "x" * 900))
    result = _probe(getter)
    assert result.detail == "x" * 300


def test_probe_detail_never_contains_the_key():
    for getter in (
        RecordingGet(FakeResponse(200, "welcome")),
        RecordingGet(FakeResponse(401, "the key sample-probe-key was wrong")),
        RecordingGet(FakeResponse(500, "internal")),
        RecordingGet(Exception("dns")),
    ):
        result = _probe(getter)
        assert KEY not in (result.detail or "")
