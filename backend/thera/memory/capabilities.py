"""App Capabilities — per-app grounding rungs (ADR-0006, layer 2).

An entry records the rung the grounding resolver should *start* at for an app,
so the resolver skips rungs it already knows are dead. The entry also records
**how it was keyed**, because that decides when it dies:

* ``version`` — native apps. Keyed on the binary's version hash; survives app
  restarts and session changes, dies when the binary changes.
* ``session`` — Electron/webview apps. Keyed on the loaded page, which is not
  knowable from the binary, so the entry is scoped to the current session and
  dies when the session changes.

Invalidation (ADR-0006) is failure-driven with a TTL safety net:

===========================  ==========================================
version-hash change          native entry no longer matches its binary
app close                    :meth:`CapabilityStore.invalidate_on_close`
action failure               :meth:`CapabilityStore.record_action_failure`
24h TTL                      safety net against slow drift
===========================  ==========================================

A **cache miss is the point**, not a bug: the resolver's contract is
"miss on failure -> re-probe". Nothing here repairs an entry; it only ever
evicts one.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator, Mapping

from thera.contracts import CapabilityProfile

if TYPE_CHECKING:  # probe imports nothing from this module; kept type-only
    from thera.memory.probe import CapabilityProbe

#: Env var override for the capabilities file, mirroring the pc_profile one.
CAPABILITIES_PATH_ENV = "THERA_CAPABILITIES_PATH"

DEFAULT_CAPABILITIES_RELATIVE = Path(".thera") / "capabilities.json"

#: Safety-net TTL. The failure-driven rules are primary; this only catches slow
#: drift that never produced an observable failure.
DEFAULT_TTL_SECONDS = 24 * 60 * 60


@dataclass
class _Entry:
    """A stored capability plus the keying metadata needed to judge it."""

    profile: CapabilityProfile
    stored_at: float
    version_hash: str | None = None
    session_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "app": self.profile.app,
            "keyed_by": self.profile.keyed_by,
            "has_cli": self.profile.has_cli,
            "has_dom": self.profile.has_dom,
            "has_a11y": self.profile.has_a11y,
            "is_canvas": self.profile.is_canvas,
            "stored_at": self.stored_at,
            "version_hash": self.version_hash,
            "session_id": self.session_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "_Entry":
        """Strict about types (L-4): the rung flags are bools, not truthy.

        A wrong-typed field raises ``ValueError`` so ``_load`` drops the whole
        record — the cache miss then re-probes — instead of coercion, where
        ``bool("false") is True`` would arm rungs the app never had. A missing
        field still loads with the documented default.
        """

        def _field_bool(key: str) -> bool:
            value = data.get(key, False)
            if type(value) is not bool:
                raise ValueError(
                    f"capability field {key!r} must be a bool, "
                    f"got {type(value).__name__}"
                )
            return value

        has_cli = data.get("has_cli")
        if has_cli is not None and type(has_cli) is not bool:
            raise ValueError(
                f"capability field 'has_cli' must be a bool or None, "
                f"got {type(has_cli).__name__}"
            )

        profile = CapabilityProfile(
            app=data["app"],
            has_cli=has_cli,
            has_dom=_field_bool("has_dom"),
            has_a11y=_field_bool("has_a11y"),
            is_canvas=_field_bool("is_canvas"),
            keyed_by=data.get("keyed_by", "version"),
        )
        return cls(
            profile=profile,
            stored_at=float(data.get("stored_at", 0.0)),
            version_hash=data.get("version_hash"),
            session_id=data.get("session_id"),
        )


def default_capabilities_path() -> Path:
    override = os.environ.get(CAPABILITIES_PATH_ENV)
    if override:
        return Path(override)
    return Path.home() / DEFAULT_CAPABILITIES_RELATIVE


def _normalise(app: str) -> str:
    return app.strip().casefold()


class CapabilityStore:
    """Reads and writes ``~/.thera/capabilities.json``.

    Parameters
    ----------
    path:
        Where the JSON lives. Injectable so tests never touch ``~/.thera``.
    clock:
        Zero-argument callable returning the current epoch seconds. Injected in
        tests to make TTL behaviour deterministic.
    ttl_seconds:
        Safety-net lifetime for an entry.
    version_hash:
        Hash of the binary of the app currently being asked about. Compared
        against a native entry's stored hash.
    session_id:
        Identifier of the current session. Compared against a webview entry's
        stored session.
    """

    def __init__(
        self,
        path: Path | None = None,
        clock: Callable[[], float] = time.time,
        ttl_seconds: float = DEFAULT_TTL_SECONDS,
        version_hash: str | None = None,
        session_id: str | None = None,
    ) -> None:
        self.path = path if path is not None else default_capabilities_path()
        self._clock = clock
        self._ttl = ttl_seconds
        self._version_hash = version_hash
        self._session_id = session_id
        self._entries: dict[str, _Entry] = {}
        self._load()

    # -- reading -----------------------------------------------------------

    def get(
        self,
        app: str,
        *,
        version_hash: str | None = None,
        session_id: str | None = None,
    ) -> CapabilityProfile | None:
        """Return the capability entry for ``app``, or ``None`` if unusable.

        ``None`` means "re-probe". An entry is unusable when it has expired,
        when a native entry's binary hash no longer matches the caller's, or
        when a webview entry belongs to a different session. A mismatch evicts
        the entry, since the ADR treats a changed key as a dead entry, not a
        stale-but-usable one.

        As in :meth:`put`, the hash/session default to the store-level values
        when the caller does not pass one.
        """
        key = _normalise(app)
        entry = self._entries.get(key)
        if entry is None:
            return None

        effective_version = version_hash if version_hash is not None else self._version_hash
        effective_session = session_id if session_id is not None else self._session_id

        if self._expired(entry):
            self._evict(key)
            return None

        # A type field we do not recognise cannot be trusted.
        if entry.profile.keyed_by == "version":
            if not self._version_matches(entry, effective_version):
                self._evict(key)
                return None
        elif entry.profile.keyed_by == "session":
            if not self._session_matches(entry, effective_session):
                self._evict(key)
                return None
        else:
            self._evict(key)
            return None

        return entry.profile

    def all_entries(self) -> dict[str, CapabilityProfile]:
        """Every usable entry, evicting dead ones as they are found.

        Usable is stronger than "not expired": an entry whose key no longer
        matches (binary hash / session changed) is dead, so this applies the
        exact same key checks as :meth:`get` — enumeration cannot bypass
        invalidation.
        """
        for key in list(self._entries):
            entry = self._entries[key]
            if self._expired(entry):
                self._evict(key)
                continue
            if entry.profile.keyed_by == "version":
                if not self._version_matches(entry, self._version_hash):
                    self._evict(key)
            elif entry.profile.keyed_by == "session":
                if not self._session_matches(entry, self._session_id):
                    self._evict(key)
            else:
                self._evict(key)
        return {key: entry.profile for key, entry in self._entries.items()}

    # -- writing -----------------------------------------------------------

    def put(
        self,
        profile: CapabilityProfile,
        *,
        version_hash: str | None = None,
        session_id: str | None = None,
    ) -> None:
        """Store an entry, recording the key it was captured under.

        The key defaults to the store-level ``version_hash``/``session_id`` so
        callers configured for one machine do not have to thread them through
        every call.
        """
        key = _normalise(profile.app)
        effective_version = version_hash if version_hash is not None else self._version_hash
        effective_session = session_id if session_id is not None else self._session_id
        self._entries[key] = _Entry(
            profile=profile,
            stored_at=self._clock(),
            version_hash=effective_version,
            session_id=effective_session,
        )
        self._save()

    # -- invalidation ------------------------------------------------------

    def invalidate_on_close(self, app: str) -> bool:
        """Drop ``app``'s entry because the app was closed.

        A closed app's window tree is gone, so any DOM/AX/a11y capability
        observed through it is meaningless. Returns whether an entry was
        actually evicted.
        """
        return self._evict(_normalise(app))

    def record_action_failure(self, app: str, detail: str | None = None) -> bool:
        """Invalidate ``app`` because an action against it failed.

        This is the ADR's primary signal — a click that missed means the layout
        moved. The failure is the whole input; we do not attempt to salvage a
        partial entry. The next :meth:`get` misses and the resolver re-probes.

        ``detail`` is accepted for logging by callers; the store itself keeps
        no failure history (that belongs in Episodes).
        """
        return self._evict(_normalise(app))

    def clear(self) -> None:
        """Wipe every entry. Used by a settings "Rescan" action."""
        self._entries.clear()
        self._save()

    # -- internals ---------------------------------------------------------

    def _expired(self, entry: _Entry) -> bool:
        return (self._clock() - entry.stored_at) >= self._ttl

    def _version_matches(self, entry: _Entry, requested: str | None) -> bool:
        # Without a hash from the caller we cannot prove the binary is the one
        # the entry describes, so the entry is unusable.
        if requested is None:
            return False
        return entry.version_hash == requested

    def _session_matches(self, entry: _Entry, requested: str | None) -> bool:
        if requested is None:
            return False
        return entry.session_id == requested

    def _evict(self, key: str) -> bool:
        if key not in self._entries:
            return False
        del self._entries[key]
        self._save()
        return True

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            return
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return
        if not isinstance(data, dict):
            return
        raw_entries = data.get("entries")
        if not isinstance(raw_entries, dict):
            return
        for key, raw in raw_entries.items():
            if not isinstance(raw, dict):
                continue
            try:
                self._entries[_normalise(key)] = _Entry.from_dict(raw)
            except (KeyError, TypeError, ValueError):
                continue

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            return
        payload = {"entries": {key: e.to_dict() for key, e in self._entries.items()}}
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            # Persistence is best-effort: an unwritable cache must not break a
            # grounding lookup, which can always fall back to probing.
            return

    def __contains__(self, app: object) -> bool:
        return isinstance(app, str) and self.get(app) is not None

    def __iter__(self) -> Iterator[str]:
        return iter(self.all_entries())


class CapabilityService:
    """The lazy probe-on-first-action read path over a :class:`CapabilityStore`.

    ADR-0006: capabilities are probed the first time an action targets an app,
    cached, and never re-probed while the entry survives — the store's
    invalidation rules (app close, action failure, TTL) decide when the next
    call says "probe again". Everything the store needs to judge a key
    (``version_hash`` / ``session_id``) is threaded straight through.

    The service adds no rules of its own; it is the smallest honest glue
    between the store and the probe.
    """

    def __init__(self, store: CapabilityStore, probe: "CapabilityProbe") -> None:
        self._store = store
        self._probe = probe

    def profile_for(
        self,
        app: str,
        *,
        version_hash: str | None = None,
        session_id: str | None = None,
        keyed_by: str | None = None,
    ) -> CapabilityProfile:
        """Return the app's capabilities, probing lazily on a cache miss.

        ``keyed_by`` (``"version"`` | ``"session"``) is forwarded to the probe
        when the caller knows the keying mode better than the DOM heuristic —
        e.g. a DOM-capable Electron app pinned to ``"version"``. Without an
        explicit override, a webview probe yields a session-keyed entry that
        can never validate against a version-only store, so such a caller
        *must* pass the override (and, with it, a ``version_hash``).
        """
        cached = self._store.get(app, version_hash=version_hash, session_id=session_id)
        if cached is not None:
            return cached
        result = self._probe.probe(app, keyed_by=keyed_by)
        self._store.put(result.profile, version_hash=version_hash, session_id=session_id)
        return result.profile

    def close_app(self, app: str) -> bool:
        """App closed: drop its entry so the next action probes anew."""
        return self._store.invalidate_on_close(app)

    def action_failed(self, app: str, detail: str | None = None) -> bool:
        """Action failed against the app: the ADR's primary invalidation."""
        return self._store.record_action_failure(app, detail)
