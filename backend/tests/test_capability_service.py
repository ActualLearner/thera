"""CapabilityService — the lazy probe-on-first-action read path (ADR-0006).

The ticket's rule is "probe lazily on the first action against an app, cache
the answer, and let the store's invalidation rules decide when to ask again".
These tests run the service with a fake probe and a injected clock so no test
touches the network, the real ``~/.thera``, or wall time.
"""

from __future__ import annotations

from typing import Any

from thera.contracts import CapabilityProfile
from thera.memory.capabilities import CapabilityStore, CapabilityService
from thera.memory.probe import CapabilityProbe

# A fixed clock we advance by hand; nothing here depends on wall time
# (same convention as test_capabilities.py).
T0 = 1_700_000_000.0


class FakeClock:
    def __init__(self, now: float = T0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _probe(calls: list[str], **backend_overrides) -> CapabilityProbe:
    backends: dict[str, Any] = dict(
        cdp_reachable=lambda app: False,
        canvas_probe=lambda app: False,
        a11y_available=lambda app: False,
    )
    backends.update(backend_overrides)
    # Wrap the CLI answer so every call is recorded.
    class _RecordingProbe(CapabilityProbe):
        def probe(self, app, **kwargs):
            calls.append(app)
            return super().probe(app, **kwargs)

    return _RecordingProbe(**backends)


def _store(tmp_path, clock=None, **kwargs) -> CapabilityStore:
    return CapabilityStore(
        path=tmp_path / "capabilities.json",
        clock=clock or FakeClock(),
        **kwargs,
    )


def test_first_action_probes_and_caches(tmp_path):
    """First call probes; the result is cached and persisted.

    The store is configured with the current binary's hash — without it, a
    version-keyed entry cannot be validated and would be re-probed by design.
    """
    calls: list[str] = []
    probe = _probe(calls)
    store = _store(tmp_path, version_hash="hash-v1")
    service = CapabilityService(store=store, probe=probe)

    profile = service.profile_for("spotify")

    assert calls == ["spotify"]
    assert profile.has_cli is None  # no binaries injected, no CLI lookup
    assert store.get("spotify") == profile  # snapshot equality via loaded file


def test_second_action_reuses_cache_without_reprobing(tmp_path):
    calls: list[str] = []
    service = CapabilityService(
        store=_store(tmp_path, version_hash="hash-v1"),
        probe=_probe(calls, a11y_available=lambda app: True),
    )

    service.profile_for("spotify")
    again = service.profile_for("spotify")

    assert calls == ["spotify"]
    assert again.has_a11y is True


def test_invalidate_on_close_forces_a_reprobe(tmp_path):
    calls: list[str] = []
    store = _store(tmp_path)
    service = CapabilityService(store=store, probe=_probe(calls))

    service.profile_for("spotify")
    dropped = service.close_app("spotify")
    assert dropped is True
    service.profile_for("spotify")

    assert calls == ["spotify", "spotify"]


def test_action_failure_forces_a_reprobe(tmp_path):
    """ADR-0006: a failed click is the invalidation signal, not a timer."""
    calls: list[str] = []
    store = _store(tmp_path)
    service = CapabilityService(store=store, probe=_probe(calls))

    service.profile_for("spotify")
    dropped = service.action_failed("spotify", detail="click missed")
    assert dropped is True
    service.profile_for("spotify")

    assert calls == ["spotify", "spotify"]


def test_ttl_expiry_forces_a_reprobe(tmp_path):
    clock = FakeClock(T0)
    calls: list[str] = []
    store = _store(tmp_path, clock=clock)
    service = CapabilityService(store=store, probe=_probe(calls))

    service.profile_for("spotify")
    clock.advance(24 * 60 * 60)  # past the 24h safety net
    service.profile_for("spotify")

    assert calls == ["spotify", "spotify"]


def test_service_threads_version_hash_through_store(tmp_path):
    """A native (version-keyed) entry must only hit when the hash matches."""
    calls: list[str] = []
    store = _store(tmp_path, version_hash="hash-1")
    service = CapabilityService(store=store, probe=_probe(calls))

    first = service.profile_for("spotify", version_hash="hash-1")
    # Same binary: cache hit, no probe.
    service.profile_for("spotify", version_hash="hash-1")
    assert calls == ["spotify"]
    # The binary changed: the entry dies and the app is probed again.
    service.profile_for("spotify", version_hash="hash-2")
    assert calls == ["spotify", "spotify"]

    assert first is not None


def test_service_forwards_keyed_by_override_to_probe(tmp_path):
    """A DOM-capable Electron pinned to version keying must stay cached.

    Without the override the probe keys it ``session`` and, no session id
    being available, ``put``/``get`` can never agree — every call would miss
    and re-probe. The caller who *knows* the keying mode must be able to say
    so, and the store must then serve the entry back.
    """
    calls: list[str] = []
    store = _store(tmp_path, version_hash="hash-v1")
    service = CapabilityService(
        store=store,
        probe=_probe(calls, cdp_reachable=lambda app: True, dom_selector_ok=lambda app: True),
    )

    first = service.profile_for("code", version_hash="hash-v1", keyed_by="version")
    assert first.keyed_by == "version"

    again = service.profile_for("code", version_hash="hash-v1", keyed_by="version")
    assert calls == ["code"]  # cache hit, no re-probe
    assert again == first
