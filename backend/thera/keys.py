"""BYOK key store (ticket 27): per-leg provider keys, never in settings.json.

Three legs, one key each — a leg never borrows another leg's key. Keys are
stored in ``~/.thera/keys.json`` (mode ``0600``, atomic write, flat JSON
object ``{"stt": …, "classifier": …, "planner": …}``) or handed in through
the environment (``DEEPGRAM_API_KEY`` for speech, ``GROQ_API_KEY`` for planning
and the legacy classifier fallback).
The desktop entry loads a literal ``.env`` file before boot; this module
resolves the resulting environment and the key file without a keyring.

Resolution order :func:`resolve_key` implements (the design doc's § Keys):
an explicit argument → the shell environment → the key file → absent. The
resolved *source* is reported so a stale export cannot silently shadow a
stored key.

Persistence rules, mirroring :mod:`thera.settings` where it can and
deliberately differing where honesty demands it:

* Writes are atomic (``tempfile.mkstemp`` sibling + ``os.replace``) with the
  mode pinned to ``0600`` **before** the first byte is written (fchmod) and
  re-asserted after the replace (chmod), so no window ever exposes the file
  world-readable.
* A missing file normal; a corrupt or unreadable file claims nothing — no key
  is read out of it.
* Unlike :class:`~thera.settings.SettingsStore`, an explicit ``set`` replaces
  a corrupt/unreadable file without a ``force`` flag: the user has just typed
  a key, and refusing to accept it because an *old* file they cannot read
  would be back-handed. That file is not the user's only copy of a key we
  could never read anyway — and we never echo what it held.
* The old keys file is hashed nowhere, logged nowhere, echoed nowhere: no
  failure or status message carries key material, and the only rendering the
  store produces is :meth:`ResolvedKey.masked` (its bullets plus the final
  four characters, nothing when a key is shorter than four).

Probes (:func:`probe_key`) are one real, minimal authed HTTPS request per
leg. A key is not live until a probe says so — no cached green across
restarts, no green badge on paste.
"""

from __future__ import annotations

import os
import stat
import tempfile
import time
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Mapping, Protocol

import msgspec

#: Env var override for the keys file, mirroring ``THERA_SETTINGS_PATH``.
KEYS_PATH_ENV = "THERA_KEYS_PATH"

#: Default keys filename, relative to ``$HOME``.
DEFAULT_KEYS_RELATIVE = Path(".thera") / "keys.json"


class KeyLeg(str, Enum):
    """One provider leg. Each leg owns exactly one key."""

    STT = "stt"
    CLASSIFIER = "classifier"
    PLANNER = "planner"


#: The environment variable each leg reads (the shell-export priority step).
LEG_ENV: dict[KeyLeg, str] = {
    KeyLeg.STT: "DEEPGRAM_API_KEY",
    KeyLeg.CLASSIFIER: "GROQ_API_KEY",
    KeyLeg.PLANNER: "GROQ_API_KEY",
}

#: The provider each leg talks to (user-facing row label).
LEG_PROVIDER: dict[KeyLeg, str] = {
    KeyLeg.STT: "Deepgram",
    KeyLeg.CLASSIFIER: "Groq",
    KeyLeg.PLANNER: "Groq",
}


class _KeysFile(msgspec.Struct):
    """The on-disk ``keys.json`` schema: three optional leg strings.

    Unknown fields are ignored (a stale leg name is not corruption — the file
    may predate the current three legs). A field that is present but not a
    non-empty string is corruption, and ``msgspec`` reports it by name without
    echoing the value. ``UnsetType`` distinguishes an absent field from an
    explicit ``null``; the latter is corrupt, not "no key".
    """

    stt: str | msgspec.UnsetType = msgspec.UNSET
    classifier: str | msgspec.UnsetType = msgspec.UNSET
    planner: str | msgspec.UnsetType = msgspec.UNSET

    def leg_values(self) -> dict[KeyLeg, str | msgspec.UnsetType]:
        """The three known legs, in a shape the loader can iterate."""
        return {
            KeyLeg.STT: self.stt,
            KeyLeg.CLASSIFIER: self.classifier,
            KeyLeg.PLANNER: self.planner,
        }


def _keys_file_schema(payload: Mapping[str, str]) -> _KeysFile:
    """Build the schema for a write; absent legs encode as omitted fields."""

    def field(name: str) -> str | msgspec.UnsetType:
        return payload.get(name, msgspec.UNSET)

    return _KeysFile(
        stt=field("stt"),
        classifier=field("classifier"),
        planner=field("planner"),
    )


class KeySource(str, Enum):
    """Where the resolved key came from (shown so a stale export is visible)."""

    ENVIRONMENT = "environment"
    KEY_FILE = "key file"
    ABSENT = "absent"


class KeyFileStatus(str, Enum):
    """Why the in-memory key set is what it is (the settings-status shape)."""

    OK = "ok"
    MISSING = "missing"
    CORRUPT = "corrupt"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class ResolvedKey:
    """One leg's resolved key plus its honest source."""

    leg: KeyLeg
    key: str | None
    source: KeySource

    @property
    def present(self) -> bool:
        """A key resolves for this leg (never true for empty strings)."""
        return self.key is not None

    def masked(self) -> str | None:
        """The only key rendering the store produces: bullets + last four.

        ``None`` when the leg is absent. A key shorter than four characters
        is never revealed — the mask is bullets only in that case.
        """
        if self.key is None:
            return None
        if len(self.key) < 4:
            return MASK_PREFIX
        return MASK_PREFIX + self.key[-4:]


#: The fixed bullet prefix of every mask (length deliberate: opaque either way).
MASK_PREFIX = "••••••••"


@dataclass(frozen=True)
class KeyFileState:
    """The keys file's load state (the settings-status shape) + its mode."""

    status: KeyFileStatus
    reason: str | None
    #: Octal mode string ("0600"/"0644") on POSIX when the file exists;
    #: ``None`` on non-POSIX platforms and for a missing file. A loose mode is
    #: reported as ``reason`` while the status stays ``OK`` — readable keys
    #: are still returned; the mode is advice, not a refusal.
    mode: str | None


@dataclass(frozen=True)
class KeySaveResult:
    """Outcome of a key write or removal. ``saved=False`` names why."""

    saved: bool
    reason: str | None


class ProbeStatus(str, Enum):
    """The one closed set of probe outcomes. No free-form status strings."""

    OK = "ok"
    REJECTED = "rejected"
    UNREACHABLE = "unreachable"


@dataclass(frozen=True)
class ProbeResult:
    """One live probe: ``ok`` | ``rejected`` | ``unreachable`` at ``at``."""

    status: ProbeStatus
    at: float
    detail: str | None

    def __post_init__(self) -> None:
        """Close the set at construction: a raw string is coerced, an
        unrecognised one is a programming error."""
        if not isinstance(self.status, ProbeStatus):
            object.__setattr__(self, "status", ProbeStatus(self.status))


def default_keys_path() -> Path:
    """Env override, else ``~/.thera/keys.json``."""
    override = os.environ.get(KEYS_PATH_ENV)
    if override:
        return Path(override)
    return Path.home() / DEFAULT_KEYS_RELATIVE


def _os_error_detail(exc: OSError) -> str:
    """An actionable one-line detail without trusting ``strerror`` to exist."""
    return exc.strerror or str(exc) or exc.__class__.__name__


class _ResponseLike(Protocol):
    """The one surface of a probe's response :mod:`keys` consumes."""

    @property
    def status_code(self) -> int: ...

    @property
    def text(self) -> str: ...


class HttpGet(Protocol):
    """The one probe seam: a single HTTPS GET with headers, sync."""

    def __call__(self, url: str, headers: dict[str, str]) -> _ResponseLike: ...


#: Injectable probe transport (tests stub it; production is :func:`httpx.get`).
ProbeFn = Callable[[KeyLeg, str], ProbeResult]


PROBE_TIMEOUT_S = 10.0

PROBE_URLS: dict[KeyLeg, str] = {
    KeyLeg.STT: "https://api.deepgram.com/v1/auth/token",
    KeyLeg.CLASSIFIER: "https://api.groq.com/openai/v1/models",
    KeyLeg.PLANNER: "https://api.groq.com/openai/v1/models",
}


def _default_probe_get(url: str, headers: dict[str, str]) -> _ResponseLike:
    import httpx  # noqa: PLC0415 — matches the deferred-import pattern

    response = httpx.get(url, headers=headers, timeout=PROBE_TIMEOUT_S)
    return response


def _auth_header(leg: KeyLeg, key: str) -> str:
    """Deepgram speaks ``Token``; the OpenAI-shaped legs speak ``Bearer``."""
    return f"Token {key}" if leg is KeyLeg.STT else f"Bearer {key}"


def _collapse_and_trim(text: str, limit: int = 300) -> str:
    """Response text   →   one collapsed line, at most ``limit`` chars."""
    return " ".join(text.split())[:limit]


def _redact_key(detail: str, key: str) -> str:
    """Defence in depth: a response text that echoed the credential back is
    hardened to a full mask — invariant "no key in detail" over hope."""
    return detail.replace(key, MASK_PREFIX)


def probe_key(
    leg: KeyLeg,
    key: str,
    *,
    clock: Callable[[], float] = time.time,
    http_get: HttpGet | None = None,
) -> ProbeResult:
    """One real, minimal authed request against the leg's provider.

    ``GET`` one URL (a cheap auth'd listing / token check), 10 s timeout. A
    2xx is ``ok``; 401/403 is ``rejected`` with the provider's own response
    text; any other non-2xx is ``rejected`` as ``HTTP <n>: <text>``; any
    network/other exception is ``unreachable`` with ``<ExceptionClass>:
    <message>``. The key is never part of any ``detail`` — the header carries
    it, and the header is not what is reported.

    No caching: every probe is fresh, so ``ProbeResult.at`` is the only time
    attached (the injected ``clock``'s value). Re-probe whenever the row asks.
    """
    getter = http_get if http_get is not None else _default_probe_get
    url = PROBE_URLS[leg]
    headers = {"Authorization": _auth_header(leg, key)}
    try:
        response: _ResponseLike = getter(url, headers)
    except Exception as exc:
        # The exception text is provider/transport controlled; an echoed
        # credential is scrubbed here exactly like response text is (A6: the
        # docstring's "never part of any detail" is true of both branches).
        detail = _collapse_and_trim(
            _redact_key(f"{exc.__class__.__name__}: {exc}", key)
        )
        return ProbeResult(status=ProbeStatus.UNREACHABLE, at=clock(), detail=detail)
    text = _collapse_and_trim(response.text or "")
    try:
        code = int(response.status_code)
    except (TypeError, ValueError):
        return ProbeResult(
            status=ProbeStatus.UNREACHABLE,
            at=clock(),
            detail=f"probe response had no integer status: {type(response).__name__}",
        )
    if 200 <= code < 300:
        return ProbeResult(status=ProbeStatus.OK, at=clock(), detail=None)
    if code in (401, 403):
        return ProbeResult(
            status=ProbeStatus.REJECTED,
            at=clock(),
            detail=_redact_key(text, key) or None,
        )
    return ProbeResult(
        status=ProbeStatus.REJECTED,
        at=clock(),
        detail=_redact_key(f"HTTP {code}: {text}", key),
    )


def resolve_key(
    leg: KeyLeg,
    *,
    store: "KeyStore | None",
    explicit: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> ResolvedKey:
    """Resolution order: explicit argument → env → key file → absent.

    * ``explicit is not None`` wins; an empty/whitespace explicit value pins
      ``ABSENT`` — that is how a caller says "no key at all", overriding
      everything below it. A non-empty explicit value reports as
      ``ENVIRONMENT``: it counts as a process-level key the *process* was
      handed (an argument, an env var — both non-file sources), not one stored
      on disk. Documented here because the label is what the UI shows.
    * else a non-empty shell env value (``LEG_ENV[leg]``) is ``ENVIRONMENT``.
    * else the key file's leg (when ``store`` is wired) is ``KEY_FILE``.
    * ``store=None`` skips the file step instead of touching the home.
    """
    env = os.environ if environ is None else environ
    if explicit is not None:
        text = explicit.strip()
        if text:
            return ResolvedKey(leg=leg, key=text, source=KeySource.ENVIRONMENT)
        return ResolvedKey(leg=leg, key=None, source=KeySource.ABSENT)
    value = env.get(LEG_ENV[leg])
    if isinstance(value, str) and value.strip():
        return ResolvedKey(leg=leg, key=value.strip(), source=KeySource.ENVIRONMENT)
    if store is not None:
        key = store.get(leg)
        if key:
            return ResolvedKey(leg=leg, key=key, source=KeySource.KEY_FILE)
    return ResolvedKey(leg=leg, key=None, source=KeySource.ABSENT)


class KeyStore:
    """File-backed per-leg keys with the settings store's honest degradation.

    Parameters
    ----------
    path:
        The JSON file path. Injectable so tests never touch ``~/.thera``.
        Defaults to :func:`default_keys_path`.
    clock:
        Zero-argument epoch-seconds callable, validated like
        :class:`~thera.settings.SettingsStore`'s. Reserved for future
        timestamped results.

    Keys are loaded once at construction; ``set`` / ``remove`` keep the
    in-memory view live. Corrupt data claims nothing: no key is read out of
    it. A corrupt/unreadable file is replaced by an explicit ``set`` (the
    user typed a key) — see the module docstring for why this differs from
    settings' refuse-until-moved.
    """

    def __init__(self, path: Path | None = None, *, clock: Callable[[], float] = time.time) -> None:
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")
        self._path = Path(path) if path is not None else default_keys_path()
        self._clock = clock
        self._keys: dict[KeyLeg, str] = {}
        self._state = KeyFileState(status=KeyFileStatus.MISSING, reason=None, mode=None)
        self._load()

    # -- state --------------------------------------------------------------

    @property
    def path(self) -> Path:
        """The real file path (never key material)."""
        return self._path

    @property
    def keys(self) -> dict[KeyLeg, str]:
        """The loaded keys only (corrupt data contributes nothing)."""
        return dict(self._keys)

    def get(self, leg: KeyLeg) -> str | None:
        """One loaded key, or ``None``."""
        return self._keys.get(leg)

    def state(self) -> KeyFileState:
        """The file's load state as of the last load/save."""
        return self._state

    # -- writes -------------------------------------------------------------

    def set(self, leg: KeyLeg, key: str) -> KeySaveResult:
        """Validate then persist one leg's key, atomically, preserving others.

        Invalid input (a non-:class:`KeyLeg` leg, a blank or non-string key)
        changes nothing and returns ``saved=False`` with a reason that never
        echoes the offered key. A corrupt or unreadable file is replaced (see
        the module docstring). On a write failure the in-memory keys are
        unchanged — the file is the authority this store can not yet honour.
        """
        if not isinstance(leg, KeyLeg):
            return KeySaveResult(
                saved=False,
                reason=f"unknown key leg: expected one of "
                f"{', '.join(member.value for member in KeyLeg)}, "
                f"got {type(leg).__name__}",
            )
        if not isinstance(key, str) or not key.strip():
            return KeySaveResult(
                saved=False, reason="a key must be a non-empty string"
            )
        text = key.strip()
        payload = {member.value: value for member, value in self._keys.items()}
        payload[leg.value] = text
        saved, reason = self._write(payload)
        if not saved:
            return KeySaveResult(saved=False, reason=reason)
        self._keys[leg] = text
        self._refresh_state_after_write()
        return KeySaveResult(saved=True, reason=None)

    def remove(self, leg: KeyLeg) -> KeySaveResult:
        """Remove one leg and rewrite atomically (``{}`` when nothing is left).

        Removing an already-absent leg is an honest no-op: ``saved=True`` with
        the reason ``"no stored key for <leg>"`` so the UI can say *nothing
        changed* — it did not delete what was not there, and rewriting the
        file to claim a removal it could not affect would be a lie about a
        write that never happened.
        """
        if not isinstance(leg, KeyLeg):
            return KeySaveResult(
                saved=False,
                reason=f"unknown key leg: expected one of "
                f"{', '.join(member.value for member in KeyLeg)}, "
                f"got {type(leg).__name__}",
            )
        if leg not in self._keys:
            return KeySaveResult(
                saved=True, reason=f"no stored key for {leg.value}"
            )
        payload = {
            member.value: value
            for member, value in self._keys.items()
            if member is not leg
        }
        saved, reason = self._write(payload)
        if not saved:
            return KeySaveResult(saved=False, reason=reason)
        del self._keys[leg]
        self._refresh_state_after_write()
        return KeySaveResult(saved=True, reason=None)

    # -- internals ----------------------------------------------------------

    def _write(self, payload: dict[str, str]) -> tuple[bool, str | None]:
        """Atomic 0600 write: fchmod before the bytes, chmod after the replace.

        ``os.fchmod`` runs *before* ``os.fdopen`` writes the payload so no
        window exposes a world-readable key file; the post-replace
        ``os.chmod`` re-asserts 0600 because ``os.replace`` copies the temp
        inode's attributes, not a mode we chose for the destination name.
        """
        parent = self._path.parent
        fd: int | None = None
        tmp_path: Path | None = None
        try:
            parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self._path.name}.", suffix=".tmp", dir=str(parent)
            )
            tmp_path = Path(tmp_name)
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                fd = None  # fdopen owns the fd now
                handle.write(msgspec.json.encode(_keys_file_schema(payload)).decode("utf-8"))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self._path)
            tmp_path = None
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                # The temp inode was fchmod'd 0600 before the first byte, and
                # ``os.replace`` carries that inode's mode, so the destination
                # is already private: a failed re-assert cannot make it
                # looser. Reporting the write as failed here would be the lie
                # (the key IS on disk); the mode was never loose to begin
                # with.
                pass
        except OSError as exc:
            reason = f"could not write keys {self._path}: {_os_error_detail(exc)}"
            return False, reason
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        return True, None

    def _refresh_state_after_write(self) -> None:
        """After a successful write the file is, by construction, OK at 0600."""
        mode = self._file_mode()
        if mode is not None and mode != "0600":
            self._state = KeyFileState(
                status=KeyFileStatus.OK,
                reason=f"keys file mode {mode}; expected 0600",
                mode=mode,
            )
            return
        self._state = KeyFileState(
            status=KeyFileStatus.OK, reason=None, mode=mode
        )

    def _file_mode(self) -> str | None:
        """The octal mode string on POSIX, else ``None``."""
        if os.name != "posix":
            return None
        try:
            return format(stat.S_IMODE(self._path.stat().st_mode), "04o")
        except OSError:
            return None

    def _load(self) -> None:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            # Normal first run: no keys stored yet.
            self._state = KeyFileState(
                status=KeyFileStatus.MISSING, reason=None, mode=None
            )
            return
        except UnicodeDecodeError as exc:
            # Invalid UTF-8 is file corruption, not an I/O failure.
            self._state = KeyFileState(
                status=KeyFileStatus.CORRUPT,
                reason=f"keys file {self._path} is not valid UTF-8: {exc}",
                mode=None,
            )
            return
        except OSError as exc:
            self._state = KeyFileState(
                status=KeyFileStatus.UNREADABLE,
                reason=f"could not read keys {self._path}: {_os_error_detail(exc)}",
                mode=None,
            )
            self._keys = {}
            return

        mode = self._file_mode()
        try:
            data = msgspec.json.decode(text.encode("utf-8"), type=_KeysFile)
        except RecursionError:
            self._state = KeyFileState(
                status=KeyFileStatus.CORRUPT,
                reason=f"keys file {self._path} is too deeply nested to parse",
                mode=mode,
            )
            return
        except msgspec.ValidationError as exc:
            # Wrong top-level shape or a wrong-typed field. msgspec names the
            # field path (e.g. `$.stt`) and never echoes the value.
            self._state = KeyFileState(
                status=KeyFileStatus.CORRUPT,
                reason=f"keys file {self._path} does not match the keys schema: {exc}",
                mode=mode,
            )
            return
        except msgspec.DecodeError as exc:
            self._state = KeyFileState(
                status=KeyFileStatus.CORRUPT,
                reason=f"keys file {self._path} is not valid JSON: {exc}",
                mode=mode,
            )
            return

        parsed: dict[KeyLeg, str] = {}
        reason: str | None = None
        for member, value in data.leg_values().items():
            if value is msgspec.UNSET:
                continue
            if not value.strip():
                # A wrong-typed or empty value names the field, never the
                # value: a hostile or truncated file must not leak anything
                # into the reason a UI shows.
                reason = (
                    f"keys file {self._path}: field {member.value!r} must be "
                    "a non-empty string"
                )
                break
            parsed[member] = value.strip()

        if reason is not None:
            self._state = KeyFileState(
                status=KeyFileStatus.CORRUPT, reason=reason, mode=mode
            )
            return
        self._keys = parsed
        if mode is not None and mode != "0600":
            self._state = KeyFileState(
                status=KeyFileStatus.OK,
                reason=f"keys file mode {mode}; expected 0600",
                mode=mode,
            )
        else:
            self._state = KeyFileState(
                status=KeyFileStatus.OK, reason=None, mode=mode
            )


__all__ = [
    "DEFAULT_KEYS_RELATIVE",
    "KEYS_PATH_ENV",
    "LEG_ENV",
    "LEG_PROVIDER",
    "PROBE_TIMEOUT_S",
    "PROBE_URLS",
    "HttpGet",
    "KeyFileState",
    "KeyFileStatus",
    "KeyLeg",
    "KeySaveResult",
    "KeySource",
    "KeyStore",
    "MASK_PREFIX",
    "ProbeFn",
    "ProbeResult",
    "ResolvedKey",
    "default_keys_path",
    "probe_key",
    "resolve_key",
]
