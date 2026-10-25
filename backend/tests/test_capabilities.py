"""App Capabilities store tests (ADR-0006, layer 2).

Covers the four invalidation rules — version-hash change, app close, action
failure, 24h TTL — plus the keying distinction between native (version) and
webview (session) apps. No test touches the real ``~/.thera``.
"""

from __future__ import annotations

import json

import pytest

from thera.contracts import CapabilityProfile
from thera.memory.capabilities import (
    DEFAULT_TTL_SECONDS,
    CapabilityStore,
    default_capabilities_path,
)

# A fixed clock we advance by hand; nothing here depends on wall time.
T0 = 1_700_000_000.0


class FakeClock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _store(tmp_path, clock=None, **kwargs) -> CapabilityStore:
    # A configured store knows its own machine: the default version hash and
    # session id stand in for "the binary/app page we are currently looking at".
    kwargs.setdefault("version_hash", "hash-v1")
    kwargs.setdefault("session_id", "session-A")
    return CapabilityStore(
        path=tmp_path / "capabilities.json",
        clock=clock or FakeClock(),
        **kwargs,
    )


def _profile(app="spotify", **overrides) -> CapabilityProfile:
    base = dict(
        app=app,
        has_cli=True,
        has_dom=False,
        has_a11y=False,
        is_canvas=False,
        keyed_by="version",
    )
    base.update(overrides)
    return CapabilityProfile(**base)


# --------------------------------------------------------------------------
# Basic get / put
# --------------------------------------------------------------------------


def test_get_returns_none_for_unknown_app(tmp_path):
    assert _store(tmp_path).get("never-seen") is None


def test_put_then_get_round_trips_profile(tmp_path):
    store = _store(tmp_path)
    profile = _profile(has_dom=True, has_a11y=True)
    store.put(profile)
    assert store.get("spotify") == profile


def test_put_persists_to_disk_and_a_fresh_store_reads_it(tmp_path):
    path = tmp_path / "capabilities.json"
    clock = FakeClock()
    store = CapabilityStore(path=path, clock=clock, version_hash="hash-v1")
    store.put(_profile())

    reloaded = CapabilityStore(path=path, clock=clock, version_hash="hash-v1")
    assert reloaded.get("spotify") is not None
    assert reloaded.get("spotify").has_cli is True


def test_get_is_case_insensitive_on_app_name(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(app="Spotify"))
    assert store.get("spotify") is not None
    assert store.get("SPOTIFY") is not None


# --------------------------------------------------------------------------
# Rule 1 — version-hash change invalidates a native entry
# --------------------------------------------------------------------------


def test_version_hash_change_invalidates_version_keyed_entry(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(keyed_by="version"), version_hash="hash-v1")
    assert store.get("spotify") is not None

    # Same app, new binary: the entry must be considered stale.
    assert store.get("spotify", version_hash="hash-v2") is None


def test_version_hash_unchanged_keeps_version_keyed_entry(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(keyed_by="version"), version_hash="hash-v1")
    assert store.get("spotify", version_hash="hash-v1") is not None


def test_version_keyed_entry_without_known_hash_is_not_readable(tmp_path):
    store = CapabilityStore(
        path=tmp_path / "capabilities.json",
        clock=FakeClock(),
        version_hash=None,
    )
    store.put(_profile(keyed_by="version"), version_hash="hash-v1")
    # Caller cannot prove the version, so the entry cannot be trusted.
    assert store.get("spotify", version_hash=None) is None


def test_version_hash_change_does_not_affect_session_keyed_entry(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(app="slack", keyed_by="session"), version_hash="hash-v1")
    assert store.get("slack", version_hash="hash-v2") is not None


# --------------------------------------------------------------------------
# Rule 2 — session-keyed entries do not survive a session change
# --------------------------------------------------------------------------


def test_session_keyed_entry_invalidated_on_session_change(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(app="slack", keyed_by="session"), session_id="session-A")
    assert store.get("slack", session_id="session-A") is not None
    assert store.get("slack", session_id="session-B") is None


def test_session_keyed_entry_without_known_session_is_not_readable(tmp_path):
    store = CapabilityStore(
        path=tmp_path / "capabilities.json",
        clock=FakeClock(),
        session_id=None,
    )
    store.put(_profile(app="slack", keyed_by="session"), session_id="session-A")
    assert store.get("slack", session_id=None) is None


def test_version_keyed_entry_survives_session_change(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(keyed_by="version"), version_hash="hash-v1")
    assert store.get("spotify", session_id="session-B", version_hash="hash-v1") is not None


def test_new_store_with_different_session_drops_session_entries(tmp_path):
    path = tmp_path / "capabilities.json"
    CapabilityStore(path=path, clock=FakeClock(), session_id="session-A").put(
        _profile(app="slack", keyed_by="session"), session_id="session-A"
    )
    # A fresh process in a new session: webview entries must not come back.
    fresh = CapabilityStore(path=path, clock=FakeClock(), session_id="session-B")
    assert fresh.get("slack", session_id="session-B") is None


def test_new_store_with_different_version_drops_version_entries(tmp_path):
    path = tmp_path / "capabilities.json"
    CapabilityStore(path=path, clock=FakeClock()).put(
        _profile(keyed_by="version"), version_hash="hash-v1"
    )
    # A fresh process whose binary changed: the native entry must not come back.
    changed = CapabilityStore(path=path, clock=FakeClock())
    assert changed.get("spotify", version_hash="hash-v2") is None
    # The mismatch is permanent, not just a per-call miss: the entry is gone.
    assert CapabilityStore(path=path, clock=FakeClock()).get(
        "spotify", version_hash="hash-v1"
    ) is None


_ENTRY = {
    "app": "spotify",
    "keyed_by": "version",
    "has_cli": None,
    "has_dom": False,
    "has_a11y": False,
    "is_canvas": False,
    "stored_at": T0,
    "version_hash": "hash-v1",
    "session_id": None,
}


@pytest.mark.parametrize(
    ("field", "corrupt_value"),
    [
        ("has_dom", "false"),
        ("has_a11y", "false"),
        ("is_canvas", "false"),
        ("has_cli", "yes"),
    ],
)
def test_a_corrupt_bool_capability_is_dropped_not_coerced(tmp_path, field, corrupt_value):
    """L-4: `from_dict` coerced the rung flags with ``bool(...)``; the string
    ``"false"`` loaded as True, so a corrupt record would send the resolver
    grounding through rungs the app never had. `has_cli` went through
    unvalidated entirely. A bool field must be a bool: the corrupt record is
    dropped and the cache miss triggers a re-probe."""

    path = tmp_path / "capabilities.json"
    path.write_text(json.dumps({"entries": {"spotify": {**_ENTRY, field: corrupt_value}}}))

    store = CapabilityStore(path=path, clock=FakeClock())

    assert store.get("spotify", version_hash="hash-v1") is None
    assert store.all_entries() == {}, "the corrupt record was dropped, not sanitized"


def test_older_files_missing_bool_fields_still_load(tmp_path):
    """Strictness is type-strictness, not key-strictness: the store's own
    writer always emits every field, but hand-stripped entries keep loading
    with the documented defaults instead of being dropped."""

    path = tmp_path / "capabilities.json"
    path.write_text(json.dumps({"entries": {"spotify": {
        "app": "spotify", "keyed_by": "version", "stored_at": T0,
        "version_hash": "hash-v1",
    }}}))

    store = CapabilityStore(path=path, clock=FakeClock())

    profile = store.get("spotify", version_hash="hash-v1")
    assert profile is not None
    assert profile.has_cli is None
    assert profile.has_dom is False
    assert profile.has_a11y is False
    assert profile.is_canvas is False


def test_corrupt_capabilities_send_the_resolver_to_a_conservative_reprobe(tmp_path):
    """L-4 end-to-end: the corrupt `"has_dom": "false"` record is dropped (the
    old coercion would have armed the DOM rung), the service re-probes, and
    the conservative default profile — every rung closed — leaves EWMH as the
    only grounding rung."""

    from thera.grounding.resolver import GroundingMethod, Resolver
    from thera.memory.capabilities import CapabilityService
    from thera.memory.probe import ProbeResult

    path = tmp_path / "capabilities.json"
    path.write_text(json.dumps({"entries": {"spotify": {**_ENTRY, "has_dom": "false"}}}))

    class _DefaultProbe:
        def probe(self, app, *, keyed_by=None):
            return ProbeResult(
                profile=CapabilityProfile(
                    app=app,
                    has_cli=None,
                    has_dom=False,
                    has_a11y=False,
                    is_canvas=False,
                    keyed_by=keyed_by or "version",
                ),
                reasons=(),
            )

    store = CapabilityStore(path=path, clock=FakeClock(), version_hash="hash-v1")
    service = CapabilityService(store, _DefaultProbe())
    resolver = Resolver(cdp=None, wmctrl=None, capabilities=service.profile_for, atspi=None)

    order = resolver.rung_order(service.profile_for("spotify"))

    assert order == (GroundingMethod.EWMH,)


def test_all_entries_honours_key_validation(tmp_path):
    """Enumerating must not bypass the version/session invalidation rules.

    ``all_entries`` advertises "usable entries"; an entry dead by keying is
    expelled here exactly as :meth:`get` would expel it.
    """
    path = tmp_path / "capabilities.json"
    store = CapabilityStore(
        path=path,
        clock=FakeClock(),
        version_hash="hash-v1",
        session_id="session-A",
    )
    store.put(_profile(keyed_by="version"), version_hash="hash-v1")
    store.put(_profile(app="slack", keyed_by="session"), session_id="session-A")
    assert set(store.all_entries()) == {"spotify", "slack"}

    # A consumer in the new session/binary sees nothing dead leak through.
    store_new_keys = CapabilityStore(
        path=path,
        clock=FakeClock(),
        version_hash="hash-v2",
        session_id="session-B",
    )
    assert store_new_keys.all_entries() == {}
    # And the dead entries were evicted from the file, as get() would do.
    assert CapabilityStore(path=path, clock=FakeClock(), version_hash="hash-v3").all_entries() == {}


# --------------------------------------------------------------------------
# Rule 3 — app close invalidates
# --------------------------------------------------------------------------


def test_invalidate_on_close_drops_entry(tmp_path):
    store = _store(tmp_path)
    store.put(_profile())
    store.invalidate_on_close("spotify")
    assert store.get("spotify") is None


def test_invalidate_on_close_is_a_noop_for_unknown_app(tmp_path):
    store = _store(tmp_path)
    store.invalidate_on_close("never-seen")  # must not raise


def test_invalidate_on_close_leaves_other_apps_alone(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(app="spotify"))
    store.put(_profile(app="code"))
    store.invalidate_on_close("spotify")
    assert store.get("spotify") is None
    assert store.get("code") is not None


# --------------------------------------------------------------------------
# Rule 4 — action failure invalidates
# --------------------------------------------------------------------------


def test_record_action_failure_invalidates_entry(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(has_dom=True, has_a11y=True))
    store.record_action_failure("spotify", detail="click missed")
    assert store.get("spotify") is None


def test_record_action_failure_is_a_noop_for_unknown_app(tmp_path):
    store = _store(tmp_path)
    store.record_action_failure("never-seen")  # must not raise


def test_record_action_failure_returns_true_when_it_evicted(tmp_path):
    store = _store(tmp_path)
    store.put(_profile())
    assert store.record_action_failure("spotify") is True
    assert store.record_action_failure("spotify") is False


def test_after_action_failure_next_get_is_miss_so_caller_reprobes(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(has_dom=True))
    store.record_action_failure("spotify")

    # The ADR's contract: failure -> next lookup misses -> resolver re-probes.
    assert store.get("spotify") is None
    store.put(_profile(has_dom=False, has_a11y=False, is_canvas=True))
    assert store.get("spotify").is_canvas is True


# --------------------------------------------------------------------------
# Rule 5 — 24h TTL safety net
# --------------------------------------------------------------------------


def test_entry_expires_after_24h(tmp_path):
    clock = FakeClock()
    store = _store(tmp_path, clock=clock)
    store.put(_profile())

    clock.advance(DEFAULT_TTL_SECONDS - 1)
    assert store.get("spotify") is not None

    clock.advance(2)
    assert store.get("spotify") is None


def test_ttl_boundary_exactly_at_24h_is_expired(tmp_path):
    clock = FakeClock()
    store = _store(tmp_path, clock=clock)
    store.put(_profile())
    clock.advance(DEFAULT_TTL_SECONDS)
    assert store.get("spotify") is None


def test_custom_ttl_is_honoured(tmp_path):
    clock = FakeClock()
    store = _store(tmp_path, clock=clock, ttl_seconds=60)
    store.put(_profile())
    clock.advance(61)
    assert store.get("spotify") is None


def test_expired_entry_is_removed_once_read(tmp_path):
    clock = FakeClock()
    store = _store(tmp_path, clock=clock)
    store.put(_profile())
    clock.advance(DEFAULT_TTL_SECONDS + 1)
    store.get("spotify")

    persisted = json.loads((tmp_path / "capabilities.json").read_text())
    assert "spotify" not in persisted["entries"]


# --------------------------------------------------------------------------
# Persistence details
# --------------------------------------------------------------------------


def test_entries_serialise_with_keying_metadata(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(keyed_by="version"), version_hash="abc123")
    data = json.loads((tmp_path / "capabilities.json").read_text())
    entry = data["entries"]["spotify"]
    assert entry["version_hash"] == "abc123"
    assert entry["keyed_by"] == "version"
    assert entry["stored_at"] == T0
    assert entry["has_cli"] is True
    assert entry["is_canvas"] is False


def test_corrupt_file_is_treated_as_empty(tmp_path):
    path = tmp_path / "capabilities.json"
    path.write_text("{not json", encoding="utf-8")
    store = CapabilityStore(path=path, clock=FakeClock(), version_hash="hash-v1")
    assert store.get("anything") is None
    store.put(_profile())
    assert store.get("spotify") is not None


def test_missing_file_is_treated_as_empty(tmp_path):
    store = CapabilityStore(path=tmp_path / "absent.json", clock=FakeClock())
    assert store.all_entries() == {}


def test_all_entries_skips_expired(tmp_path):
    clock = FakeClock()
    store = _store(tmp_path, clock=clock)
    store.put(_profile(app="spotify"))
    clock.advance(DEFAULT_TTL_SECONDS // 2)
    store.put(_profile(app="code"))

    names = set(store.all_entries())
    assert names == {"spotify", "code"}

    clock.advance(DEFAULT_TTL_SECONDS // 2 + 1)
    names = set(store.all_entries())
    assert names == {"code"}


def test_clear_removes_everything(tmp_path):
    store = _store(tmp_path)
    store.put(_profile(app="spotify"))
    store.put(_profile(app="code"))
    store.clear()
    assert store.all_entries() == {}
    assert store.get("spotify") is None


def test_default_capabilities_path_honours_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("THERA_CAPABILITIES_PATH", str(tmp_path / "c.json"))
    assert default_capabilities_path() == tmp_path / "c.json"


def test_default_capabilities_path_falls_back_to_home_thera(monkeypatch, tmp_path):
    monkeypatch.delenv("THERA_CAPABILITIES_PATH", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert default_capabilities_path() == tmp_path / ".thera" / "capabilities.json"


def test_put_without_version_hash_stores_null_and_is_unreadable(tmp_path):
    # A store that never learned a binary hash cannot key a native entry, so
    # the entry it writes is unusable and the next lookup re-probes.
    store = CapabilityStore(
        path=tmp_path / "capabilities.json",
        clock=FakeClock(),
        version_hash=None,
        session_id=None,
    )
    store.put(_profile())
    assert store.get("spotify") is None
