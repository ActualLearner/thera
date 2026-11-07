"""User settings — typed, best-effort persisted at ``~/.thera/settings.json``.

The file is a flat JSON object with seven typed fields (the field names are the
user-facing vocabulary from the ticket; four shipped with ticket 08, the two
machine-risk flags with ticket 18, the voice-capture flag with ticket 19):

* ``vision_toggle`` (bool, default ``False``) — ADR-0006: vision off.
* ``input_modes`` (enum, default ``hold-to-talk``) — how a turn starts.
* ``vision_needed_popup_toggle`` (bool, default ``True``) — popup opt-out.
* ``voice_verbosity`` (enum, default ``smart-on-error``) — spec story 9.
* ``prewarm_cdp`` (bool, default ``False``) — ticket-16 CDP/AX pre-warm
  service; off so a machine without Chrome only ever pays the spawn fallback.
* ``native_x11`` (bool, default ``False``) — ticket-16 pooled native X11
  command path; off keeps every xdotool/wmctrl action on the spawn fallback.
* ``voice_capture`` (bool, default ``False``) — ticket-19 real mic capture
  front-end; off so a machine without a microphone or the ``audio`` extra
  only ever runs the typed path (the same conservative pattern as the two
  machine-risk flags).

``rescan_pc`` is deliberately **not** a field. It is an action exposed as
:meth:`SettingsStore.rescan_pc`, and it never lands in this file.

Persistence rules (the part that matters on a stock laptop):

* Writes are atomic (unique temp sibling + ``os.replace``). A failed write is
  reported in :class:`SaveResult`, never raised: the machine-level failure
  (read-only disk, missing permission, full disk) must not crash an app path.
* A missing file is the normal first run: :attr:`SettingsStore.status` is
  ``MISSING`` and defaults are used.
* An unreadable file is ``UNREADABLE``; an unparsable or schema-invalid file is
  ``CORRUPT``. Both carry an actionable :attr:`SettingsStore.reason` and are
  logged. Corrupt data claims nothing — no value is read out of it — and the
  defaults are explicitly a safe runtime fallback, not a claim about the file.
  A corrupt or unreadable file is not overwritten while it is still present;
  move or delete it and retry, or ``force=True`` is the explicit way to
  replace it in place.
* Unknown keys are **kept and warned about** (forward compatibility without
  silent absorption): they are listed in :attr:`SettingsStore.unknown_keys`,
  logged, and re-emitted on save. A known key with the wrong type is not
  coerced — it makes the file ``CORRUPT`` with the offending field named.

``rescan_pc`` rebuilds the PC Profile through ticket-04's scanner and writer
(:func:`thera.memory.pc_profile.build_default_pc_profile` /
:func:`thera.memory.pc_profile.write_pc_profile`), scanning fresh and writing
the result. There is no diffing: ADR-0002's "diffed thereafter" behaviour is a
later ticket. The rescan reports a failed profile write instead of swallowing
it, so the settings surface can show the reason.

This module only stores and exposes settings. No Python consumer reads these
values yet — the HUD (ticket 05/06 scope, Rust/TS) and the voice loop are the
eventual consumers, and wiring them is deliberately out of ticket 08.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from thera.memory.pc_profile import (
    PcProfile,
    build_default_pc_profile,
    default_profile_path,
    write_pc_profile,
)

LOGGER = logging.getLogger(__name__)

#: Env var override for the settings file, mirroring ticket 04's profile var.
SETTINGS_PATH_ENV = "THERA_SETTINGS_PATH"

#: Default settings filename, relative to ``$HOME``.
DEFAULT_SETTINGS_RELATIVE = Path(".thera") / "settings.json"


class InputMode(str, Enum):
    """How the user starts a voice turn.

    ``hold-to-talk`` is the ticket's default (the milestone-1 vertical slice).
    ``wake-word`` is the always-listening activation named by spec user story 2;
    no Python consumer reads either value yet.
    """

    HOLD_TO_TALK = "hold-to-talk"
    WAKE_WORD = "wake-word"


class VoiceVerbosity(str, Enum):
    """How much Thera speaks (spec user story 9)."""

    SILENT = "silent"
    SMART_ON_ERROR = "smart-on-error"
    FULL_VOICE = "full-voice"


class SettingsStatus(str, Enum):
    """Why the in-memory values are what they are."""

    OK = "ok"
    MISSING = "missing"
    CORRUPT = "corrupt"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class SettingsValues:
    """The seven typed settings with their documented defaults."""

    vision_toggle: bool = False
    input_modes: InputMode = InputMode.HOLD_TO_TALK
    vision_needed_popup_toggle: bool = True
    voice_verbosity: VoiceVerbosity = VoiceVerbosity.SMART_ON_ERROR
    prewarm_cdp: bool = False
    native_x11: bool = False
    voice_capture: bool = False

    def __post_init__(self) -> None:
        """Normalise enum strings and reject untyped values at construction.

        The store validates caller writes too, but this dataclass is public:
        constructing it directly must not create a value whose ``to_dict``
        later fails or whose boolean is really an integer.
        """
        for name in _FIELD_NAMES:
            object.__setattr__(self, name, _coerce_field(name, getattr(self, name)))

    def to_dict(self) -> dict[str, Any]:
        """The on-disk representation (enums become their string values)."""
        return {
            "vision_toggle": self.vision_toggle,
            "input_modes": self.input_modes.value,
            "vision_needed_popup_toggle": self.vision_needed_popup_toggle,
            "voice_verbosity": self.voice_verbosity.value,
            "prewarm_cdp": self.prewarm_cdp,
            "native_x11": self.native_x11,
            "voice_capture": self.voice_capture,
        }


@dataclass(frozen=True)
class SaveResult:
    """Outcome of a settings write. ``saved=False`` carries the reason."""

    saved: bool
    reason: str | None = None
    saved_at: float | None = None


@dataclass(frozen=True)
class RescanResult:
    """Outcome of the ``rescan_pc`` action.

    ``profile`` is always the freshly scanned in-memory profile, even when
    ``saved`` is false (best-effort persistence, exactly like boot).
    """

    profile: PcProfile
    profile_path: Path
    saved: bool
    requested_at: float
    reason: str | None = None


#: Field order is the on-disk order and is part of the small public schema.
_FIELD_NAMES: tuple[str, ...] = (
    "vision_toggle",
    "input_modes",
    "vision_needed_popup_toggle",
    "voice_verbosity",
    "prewarm_cdp",
    "native_x11",
    "voice_capture",
)

_BOOL_FIELDS = frozenset(
    {
        "vision_toggle",
        "vision_needed_popup_toggle",
        "prewarm_cdp",
        "native_x11",
        "voice_capture",
    }
)
_ENUM_FIELDS: dict[str, type[Enum]] = {
    "input_modes": InputMode,
    "voice_verbosity": VoiceVerbosity,
}


def default_settings_path() -> Path:
    """Env override, else ``~/.thera/settings.json``."""
    override = os.environ.get(SETTINGS_PATH_ENV)
    if override:
        return Path(override)
    return Path.home() / DEFAULT_SETTINGS_RELATIVE


def _coerce_field(name: str, value: Any) -> Any:
    """Validate one setting value, or raise ``ValueError``.

    Used both for caller writes (where ``ValueError`` is a call-site bug) and
    for file parsing (where the loader turns it into ``CORRUPT``). Booleans are
    strict: ``1`` and ``"yes"`` are not accepted for a boolean field.
    """
    if name not in _FIELD_NAMES:
        expected = ", ".join(repr(field) for field in _FIELD_NAMES)
        # The rejected name is arbitrary caller input: never echo it, since a
        # key pasted into the wrong field would otherwise reach the log/UI.
        raise ValueError(f"unknown setting field; expected one of {expected}")

    if name in _BOOL_FIELDS:
        if type(value) is not bool:
            raise ValueError(
                f"setting {name!r} must be a boolean, got {type(value).__name__}"
            )
        return value

    enum_type = _ENUM_FIELDS[name]
    if isinstance(value, enum_type):
        return value
    allowed = ", ".join(repr(member.value) for member in enum_type)
    if isinstance(value, str):
        try:
            return enum_type(value)
        except ValueError:
            # The value is caller input and is never echoed: a key pasted
            # into the wrong setting must not reach the log or the page.
            raise ValueError(
                f"setting {name!r} must be one of {allowed}; value rejected"
            ) from None
    raise ValueError(
        f"setting {name!r} must be one of {allowed}, got {type(value).__name__}"
    )


def _as_path(value: Any, label: str) -> Path:
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{label} must be a path, got {type(value).__name__}")
    if isinstance(value, str) and not value.strip():
        raise ValueError(f"{label} must not be empty")
    return Path(value)


def _os_error_detail(exc: OSError) -> str:
    """An actionable one-line detail without trusting ``strerror`` to exist."""
    return exc.strerror or str(exc) or exc.__class__.__name__


class SettingsStore:
    """File-backed typed settings with honest degradation.

    Parameters
    ----------
    path:
        The JSON file path. Injectable so tests never touch ``~/.thera``.
        Defaults to :func:`default_settings_path` (``THERA_SETTINGS_PATH`` or
        ``~/.thera/settings.json``).
    clock:
        Zero-argument epoch-seconds callable, used to stamp
        :class:`SaveResult` / :class:`RescanResult`. Injected in tests.
    profile_path:
        Where ``rescan_pc`` writes the rebuilt PC Profile. Defaults to ticket
        04's :func:`default_profile_path` (``THERA_PC_PROFILE_PATH`` or
        ``~/.thera/pc_profile.json``).
    profile_builder:
        Zero-argument callable returning a fresh :class:`PcProfile`. Defaults
        to ticket 04's full machine scan; injected in tests.

    Constructor misuse (non-path path, non-callable clock/builder) raises
    ``ValueError``. Everything that can go wrong with the machine's filesystem
    is returned as a status/reason instead.
    """

    def __init__(
        self,
        path: Path | None = None,
        *,
        clock: Callable[[], float] = time.time,
        profile_path: Path | None = None,
        profile_builder: Callable[[], PcProfile] | None = None,
    ) -> None:
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")
        if profile_builder is not None and not callable(profile_builder):
            raise ValueError(
                "profile_builder must be callable, "
                f"got {type(profile_builder).__name__}"
            )

        self.path = _as_path(path, "path") if path is not None else default_settings_path()
        self._profile_path = (
            _as_path(profile_path, "profile_path")
            if profile_path is not None
            else default_profile_path()
        )
        self._profile_builder = profile_builder or build_default_pc_profile
        self._clock = clock

        self._values = SettingsValues()
        self._status = SettingsStatus.MISSING
        self._reason: str | None = None
        self._unknown: dict[str, Any] = {}
        self._warnings: tuple[str, ...] = ()
        self._load()

    # -- state -------------------------------------------------------------

    @property
    def values(self) -> SettingsValues:
        """The in-memory values (defaults when ``status`` says so)."""
        return self._values

    @property
    def profile_path(self) -> Path:
        """Where ``rescan_pc`` writes the PC Profile (ticket 26's Data row).

        Public because the Settings page names the real path; the path is a
        setting-adjacent fact, not a secret. ``rescan_pc`` remains the only
        writer.
        """
        return self._profile_path

    @property
    def status(self) -> SettingsStatus:
        return self._status

    @property
    def reason(self) -> str | None:
        """Actionable load reason, or ``None`` when the load was clean.

        Save failures are not stored here (they would mix a write error into a
        status that describes the loaded values); callers get them from
        :class:`SaveResult` and the warning log.
        """
        return self._reason

    @property
    def warnings(self) -> tuple[str, ...]:
        """Non-fatal load warnings (currently: unknown keys kept)."""
        return self._warnings

    @property
    def unknown_keys(self) -> tuple[str, ...]:
        """Unknown keys preserved verbatim from the file, in file order."""
        return tuple(self._unknown)

    @property
    def corrupt(self) -> bool:
        """True when the file existed but could not be trusted.

        Covers both ``CORRUPT`` (unparsable / schema-invalid) and
        ``UNREADABLE`` (permissions, I/O): neither can be read as valid
        settings, so neither may be silently overwritten.
        """
        return self._status in (SettingsStatus.CORRUPT, SettingsStatus.UNREADABLE)

    # -- writes ------------------------------------------------------------

    def set(self, field: str, value: Any, *, force: bool = False) -> SaveResult:
        """Update one typed setting in memory and persist it.

        Invalid input (unknown field or wrong type/value) is data from the
        settings surface, not a crash: it changes nothing and returns
        ``SaveResult(saved=False, reason=...)``. A persistence failure also
        does not undo the in-memory update; the app can keep running with the
        new value and surface the reason.

        ``force`` is only relevant after a corrupt or unreadable load: while
        that file is still present, a save refuses to overwrite it, because it
        may be the only copy of settings we could not read.
        """
        try:
            coerced = _coerce_field(field, value)
        except ValueError as exc:
            reason = f"invalid setting update: {exc}"
            LOGGER.warning("settings: %s", reason)
            return SaveResult(saved=False, reason=reason)
        self._values = replace(self._values, **{field: coerced})
        return self.save(force=force)

    def update(self, *, force: bool = False, **changes: Any) -> SaveResult:
        """Update several settings atomically (all values validated first).

        If any field name or value is invalid, nothing changes and the returned
        :class:`SaveResult` carries the reason.
        """
        coerced: dict[str, Any] = {}
        try:
            for name, value in changes.items():
                coerced[name] = _coerce_field(name, value)
        except ValueError as exc:
            reason = f"invalid settings update: {exc}"
            LOGGER.warning("settings: %s", reason)
            return SaveResult(saved=False, reason=reason)
        self._values = replace(self._values, **coerced)
        return self.save(force=force)

    def save(self, *, force: bool = False) -> SaveResult:
        """Write the current values atomically, preserving unknown keys.

        Never raises for filesystem failures. After a corrupt or unreadable
        load the write is refused while that file is still at ``self.path``;
        move/delete it and retry, or pass ``force=True`` to replace it. The
        ``exists()`` re-check keeps the remedy honest — the status is
        snapshotted at construction, so a refusal cannot rely on the file
        having been deleted already. A successful write flips ``status`` to
        ``OK``.
        """
        if (
            self._status in (SettingsStatus.CORRUPT, SettingsStatus.UNREADABLE)
            and not force
            and self.path.exists()
        ):
            reason = (
                f"refusing to overwrite {self._status.value} settings at "
                f"{self.path}; move or delete the file and retry, or pass "
                "force=True to replace it"
            )
            LOGGER.warning("settings: %s", reason)
            return SaveResult(saved=False, reason=reason)

        payload = {**self._unknown, **self._values.to_dict()}
        parent = self.path.parent
        tmp_path: Path | None = None
        try:
            parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=f".{self.path.name}.", suffix=".tmp", dir=str(parent)
            )
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2)
                handle.write("\n")
            os.replace(tmp_path, self.path)
            tmp_path = None
        except OSError as exc:
            reason = f"could not write settings {self.path}: {_os_error_detail(exc)}"
            LOGGER.warning("settings: %s", reason)
            # Deliberately do not overwrite the load reason: ``status`` and
            # ``reason`` describe the loaded values, not the last write.
            return SaveResult(saved=False, reason=reason)
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink()
                except OSError:
                    pass

        self._status = SettingsStatus.OK
        self._reason = None
        return SaveResult(saved=True, saved_at=self._clock())

    # -- PC Profile rescan (the ``rescan_pc`` action, never a stored flag) --

    def rescan_pc(self) -> RescanResult:
        """Rebuild the PC Profile fresh and persist it (ticket 04).

        Uses the same scanner and atomic writer as boot, but reports a write
        failure instead of swallowing it. The existing profile is never read:
        this is a fresh write-only scan, not a diff (ADR-0002's diff-tracking
        is a later ticket).
        """
        requested_at = self._clock()
        profile = self._profile_builder()
        try:
            write_pc_profile(profile, self._profile_path)
        except OSError as exc:
            reason = (
                f"PC profile was scanned but could not be written to "
                f"{self._profile_path}: {_os_error_detail(exc)}"
            )
            LOGGER.warning("settings: %s", reason)
            return RescanResult(
                profile=profile,
                profile_path=self._profile_path,
                saved=False,
                requested_at=requested_at,
                reason=reason,
            )
        return RescanResult(
            profile=profile,
            profile_path=self._profile_path,
            saved=True,
            requested_at=requested_at,
        )

    # -- loading -----------------------------------------------------------

    def _load(self) -> None:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            # Normal first run: defaults, no degradation to report.
            self._status = SettingsStatus.MISSING
            return
        except UnicodeDecodeError as exc:
            # Invalid UTF-8 is file corruption, not an I/O failure.
            self._corrupt(f"settings file {self.path} is not valid UTF-8: {exc}")
            return
        except OSError as exc:
            self._degrade(
                SettingsStatus.UNREADABLE,
                f"could not read settings {self.path}: {_os_error_detail(exc)}",
            )
            return

        try:
            data = json.loads(text)
        except RecursionError:
            # json.loads raises RecursionError (not ValueError) on extreme
            # nesting; a hostile/corrupt file must still not crash startup.
            self._corrupt(f"settings file {self.path} is too deeply nested to parse")
            return
        except ValueError as exc:
            self._corrupt(f"settings file {self.path} is not valid JSON: {exc}")
            return
        if not isinstance(data, dict):
            self._corrupt(
                f"settings file {self.path} must contain a JSON object, "
                f"got {type(data).__name__}"
            )
            return

        parsed: dict[str, Any] = {}
        for name in _FIELD_NAMES:
            if name not in data:
                continue
            try:
                parsed[name] = _coerce_field(name, data[name])
            except ValueError as exc:
                self._corrupt(f"settings file {self.path}: {exc}")
                return

        unknown = {key: value for key, value in data.items() if key not in _FIELD_NAMES}
        self._values = replace(self._values, **parsed)
        self._unknown = unknown
        self._status = SettingsStatus.OK
        self._reason = None
        if unknown:
            warning = f"unknown setting key(s) kept: {', '.join(unknown)}"
            self._warnings = (warning,)
            LOGGER.warning("settings: %s", warning)

    def _degrade(self, status: SettingsStatus, reason: str) -> None:
        """Keep the defaults and record an honest, logged reason."""
        self._values = SettingsValues()
        self._status = status
        self._reason = reason
        self._unknown = {}
        self._warnings = ()
        LOGGER.warning("settings: %s; using defaults", reason)

    def _corrupt(self, reason: str) -> None:
        """A file we cannot trust claims nothing; defaults are a fallback."""
        self._degrade(SettingsStatus.CORRUPT, reason)
