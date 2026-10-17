"""PC Profile — the boot-time snapshot of the machine (ADR-0006, layer 1).

The profile answers one question for Tier 1: *what can this machine actually
launch?* Installed applications come from ``.desktop`` files, PATH binaries from
a directory scan (never a ``which`` spawn per binary), common dirs from a fixed
list filtered to what exists, and the session type from ``XDG_SESSION_TYPE``.
Flatpak apps are detected only when the ``flatpak`` binary is present.

Everything here degrades: missing directories, absent flatpak, unparsable
``.desktop`` files, and a missing profile file are all normal, not errors. The
one thing that must never happen is a crash at boot on a stock laptop.

The scanner takes its inputs as arguments (``desktop_dirs``, ``path_dirs``,
``home``, ``env``, ``flatpak_list_output``). The real system locations live only
in :func:`build_default_pc_profile`, so tests point the scanner at fixtures.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

#: Env var that overrides where the profile JSON lives. Also used by tests to
#: keep writes out of the real ``~/.thera``.
PROFILE_PATH_ENV = "THERA_PC_PROFILE_PATH"

#: Default profile filename, relative to ``$HOME``.
DEFAULT_PROFILE_RELATIVE = Path(".thera") / "pc_profile.json"

#: Common user directories worth naming in the profile. Kept short on purpose;
#: this is a hint for planners, not an index of the home directory.
COMMON_DIR_NAMES = ("projects", "Documents", "Downloads")

#: System-wide application directories, searched before the per-user ones.
DEFAULT_DESKTOP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
)


@dataclass(frozen=True)
class DesktopApp:
    """One installed application parsed from a ``.desktop`` file.

    ``exec_line`` keeps the raw ``Exec=`` value, including field codes like
    ``%U``. Normalising those is the planner's job, not the scanner's —
    dropping ``%U`` here would lose the information that the app wants a URL.
    """

    name: str
    exec_line: str
    no_display: bool = False
    source: str | None = None

    @property
    def binary(self) -> str:
        """Best-effort executable name pulled out of ``exec_line``.

        Used to relate a desktop entry to a PATH binary. Command-line
        arguments and ``env VAR=...`` prefixes are stripped; the result is a
        guess and callers must treat it as one.
        """
        tokens = self.exec_line.split()
        while tokens:
            token = tokens[0]
            # Skip `env FOO=bar` style prefixes and `VAR=value` assignments.
            if token == "env":
                tokens = tokens[1:]
                continue
            if "=" in token and not token.startswith("/"):
                tokens = tokens[1:]
                continue
            break
        if not tokens:
            return ""
        return os.path.basename(tokens[0])


@dataclass(frozen=True)
class FlatpakApp:
    """One installed flatpak application."""

    app_id: str
    name: str

    @property
    def invocation(self) -> str:
        """How to launch this app from the shell."""
        return f"flatpak run {self.app_id}"


@dataclass
class PcProfile:
    """The whole machine snapshot as of boot.

    Mutable (not frozen) because a boot rescan or the settings ``Rescan PC``
    button replaces fields in place before the profile is written back out.
    """

    desktop_apps: list[DesktopApp] = field(default_factory=list)
    path_binaries: list[str] = field(default_factory=list)
    common_dirs: list[str] = field(default_factory=list)
    session_type: str = "unknown"
    flatpak_apps: list[FlatpakApp] = field(default_factory=list)
    generated_at: float = field(default_factory=time.time)

    # -- serialisation -----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "desktop_apps": [asdict(a) for a in self.desktop_apps],
            "path_binaries": list(self.path_binaries),
            "common_dirs": list(self.common_dirs),
            "session_type": self.session_type,
            "flatpak_apps": [asdict(a) for a in self.flatpak_apps],
            "generated_at": self.generated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PcProfile":
        return cls(
            desktop_apps=[
                DesktopApp(
                    name=a["name"],
                    exec_line=a.get("exec_line", ""),
                    no_display=bool(a.get("no_display", False)),
                    source=a.get("source"),
                )
                for a in data.get("desktop_apps", [])
            ],
            path_binaries=list(data.get("path_binaries", [])),
            common_dirs=list(data.get("common_dirs", [])),
            session_type=data.get("session_type", "unknown"),
            flatpak_apps=[
                FlatpakApp(app_id=a["app_id"], name=a.get("name", a["app_id"]))
                for a in data.get("flatpak_apps", [])
            ],
            generated_at=float(data.get("generated_at", time.time())),
        )

    # -- lookup helpers ----------------------------------------------------

    def find_app(self, name: str) -> DesktopApp | None:
        """Case-insensitive lookup of a desktop app by display name."""
        needle = name.strip().casefold()
        for app in self.desktop_apps:
            if app.name.casefold() == needle:
                return app
        return None

    def find_flatpak(self, name: str) -> FlatpakApp | None:
        """Look up a flatpak app by name *or* application id."""
        needle = name.strip().casefold()
        for app in self.flatpak_apps:
            if app.name.casefold() == needle or app.app_id.casefold() == needle:
                return app
        return None

    def has_binary(self, name: str) -> bool:
        return name in self.path_binaries


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def parse_desktop_file(text: str) -> DesktopApp | None:
    """Parse the ``[Desktop Entry]`` group of a ``.desktop`` file.

    Returns ``None`` when the file is not a launcher we can use: no
    ``[Desktop Entry]`` group, a ``Type`` other than ``Application``, or no
    ``Exec``. Localised ``Name[xx]`` keys are ignored in favour of the plain
    ``Name``. Keys in other groups (e.g. ``[Desktop Action ...]``) are skipped
    so an action's ``Exec`` never shadows the entry's own.
    """
    name: str | None = None
    exec_line: str | None = None
    entry_type = "Application"
    no_display = False
    in_entry = False

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_entry = line == "[Desktop Entry]"
            continue
        if not in_entry or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if key == "Name":
            name = value
        elif key == "Exec":
            exec_line = value
        elif key == "Type":
            entry_type = value
        elif key == "NoDisplay":
            no_display = value.casefold() in ("true", "1", "yes")

    if entry_type != "Application" or not name or not exec_line:
        return None
    return DesktopApp(name=name, exec_line=exec_line, no_display=no_display)


def _scan_desktop_dirs(dirs: Sequence[Path]) -> list[DesktopApp]:
    """Scan ``.desktop`` directories, later dirs overriding earlier ones.

    XDG precedence is by filename, and overriding wins even when the later
    file *hides* the app: a per-user ``NoDisplay=true`` shadows the system
    entry the way desktop environments resolve it. A non-parsable override
    claims nothing, so the earlier entry survives.
    """
    by_filename: dict[str, DesktopApp] = {}
    for directory in dirs:
        try:
            entries = sorted(directory.glob("*.desktop"))
        except OSError:
            continue
        for path in entries:
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            app = parse_desktop_file(text)
            if app is None:
                # Not a launcher we can use (corrupt / Link / no Exec): it
                # claims nothing, so it neither adds nor shadows.
                continue
            if app.no_display:
                # Installed but hidden. A hidden override *hides* the earlier
                # entry; it never becomes a shadowed leak-back.
                by_filename.pop(path.name, None)
                continue
            by_filename[path.name] = DesktopApp(
                name=app.name,
                exec_line=app.exec_line,
                no_display=app.no_display,
                source=str(path),
            )
    return sorted(by_filename.values(), key=lambda a: a.name.casefold())


def _scan_path_dirs(dirs: Sequence[Path]) -> list[str]:
    """List executable files in the given directories.

    Deliberately a directory scan, not a ``which`` per binary: no subprocess,
    no PATH lookup, no ~10ms apiece. Executability follows ``os.access`` on the
    file, and duplicate names across dirs collapse (first dir wins, matching
    PATH resolution order).
    """
    seen: dict[str, None] = {}
    for directory in dirs:
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for path in entries:
            name = path.name
            if name in seen:
                continue
            try:
                if not path.is_file() or not os.access(path, os.X_OK):
                    continue
            except OSError:
                continue
            seen[name] = None
    return sorted(seen)


def _common_dirs(home: Path) -> list[str]:
    return [str(home / name) for name in COMMON_DIR_NAMES if (home / name).is_dir()]


def _flatpak_invocation_exists() -> bool:
    for directory in _path_entries():
        candidate = directory / "flatpak"
        try:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return True
        except OSError:
            continue
    return False


def parse_flatpak_list(output: str) -> list[FlatpakApp]:
    """Parse ``flatpak list --columns=application,name`` output.

    Rows are tab-separated. A missing name falls back to the application id.
    Malformed rows are skipped rather than raising — flatpak's output is not a
    contract we control.
    """
    apps: list[FlatpakApp] = []
    for line in output.splitlines():
        line = line.rstrip("\n")
        if not line.strip():
            continue
        parts = line.split("\t")
        app_id = parts[0].strip()
        if not app_id:
            continue
        name = parts[1].strip() if len(parts) > 1 and parts[1].strip() else app_id
        apps.append(FlatpakApp(app_id=app_id, name=name))
    return apps


# --------------------------------------------------------------------------
# The default, system-facing entry point
# --------------------------------------------------------------------------


def _path_entries(env: Mapping[str, str] | None = None) -> list[Path]:
    source = os.environ if env is None else env
    raw = source.get("PATH", "")
    return [Path(p) for p in raw.split(os.pathsep) if p]


def build_default_pc_profile() -> PcProfile:
    """Build the profile from the real machine. This is the boot path.

    Thin wrapper over :func:`build_pc_profile` that supplies the actual system
    locations. Missing flatpak is normal; the scan simply yields no flatpak
    apps.
    """
    home = Path.home()
    user_desktop = home / ".local" / "share" / "applications"
    desktop_dirs = [*DEFAULT_DESKTOP_DIRS, user_desktop]

    flatpak_output: str | None = None
    if _flatpak_invocation_exists():
        flatpak_output = _run_flatpak_list()

    return build_pc_profile(
        desktop_dirs=desktop_dirs,
        path_dirs=_path_entries(),
        home=home,
        env=os.environ,
        flatpak_list_output=flatpak_output,
    )


def _run_flatpak_list() -> str | None:
    """Run ``flatpak list``. Any failure (timeout, non-zero, absence) is a
    normal no-flatpak result, not an exception."""
    try:
        result = subprocess.run(
            ["flatpak", "list", "--columns=application,name"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def build_pc_profile(
    *,
    desktop_dirs: Sequence[Path],
    path_dirs: Sequence[Path],
    home: Path,
    env: Mapping[str, str] | None = None,
    flatpak_list_output: str | None = None,
) -> PcProfile:
    """Build a profile from explicitly supplied inputs.

    This is the seam tests drive. ``build_default_pc_profile`` is the only
    caller that passes real system paths.
    """
    session_type = "unknown"
    if env is not None:
        session_type = env.get("XDG_SESSION_TYPE") or "unknown"

    flatpak_apps: list[FlatpakApp] = []
    if flatpak_list_output is not None:
        flatpak_apps = parse_flatpak_list(flatpak_list_output)

    return PcProfile(
        desktop_apps=_scan_desktop_dirs(desktop_dirs),
        path_binaries=_scan_path_dirs(path_dirs),
        common_dirs=_common_dirs(home),
        session_type=session_type,
        flatpak_apps=flatpak_apps,
        generated_at=time.time(),
    )


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------


def default_profile_path() -> Path:
    """Where the profile lives: env override, else ``~/.thera/pc_profile.json``."""
    override = os.environ.get(PROFILE_PATH_ENV)
    if override:
        return Path(override)
    return Path.home() / DEFAULT_PROFILE_RELATIVE


def write_pc_profile(profile: PcProfile, path: Path | None = None) -> Path:
    """Write the profile as JSON, creating parent directories as needed.

    Writes to a sibling temp file then renames, so a crash mid-write cannot
    leave a truncated profile that the next boot would fail to parse. If the
    rename itself fails, the temp file is unlinked: cleanup is best-effort,
    like the write, so a blocked target leaves no ``.tmp`` litter behind.
    """
    target = path if path is not None else default_profile_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(profile.to_dict(), indent=2), encoding="utf-8")
    try:
        os.replace(tmp, target)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return target


def load_pc_profile(path: Path | None = None) -> PcProfile | None:
    """Read a profile, or ``None`` if it is absent, unreadable, or invalid.

    A corrupt or missing profile is not an error: callers get ``None`` and
    the consumer decides (settings and HUD surfaces read this; boot never
    does — :func:`boot_pc_profile` rescans instead of trusting last session).
    """
    target = path if path is not None else default_profile_path()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        return PcProfile.from_dict(data)
    except (KeyError, TypeError, ValueError):
        return None


# --------------------------------------------------------------------------
# Boot build (ADR-0002: the profile is rebuilt at boot and persisted)
# --------------------------------------------------------------------------


def boot_pc_profile(
    path: Path | None = None,
    builder: Callable[[], PcProfile] | None = None,
) -> PcProfile:
    """The boot path: scan fresh, persist atomically, return the profile.

    Per ADR-0002 the PC Memory layer is rebuilt at boot rather than trusted
    from the previous session, so this never consults the existing file —
    a stale or corrupt profile is overwritten, not read. (Reading lives in
    :func:`load_pc_profile`, used by consumers other than boot.)

    Persistence is best-effort, as the module has always promised: a scan
    that succeeded is returned even when the write fails (read-only disk,
    blocked path), because boot on a stock laptop must not crash.

    ``builder`` is the test seam; the default is a full machine scan.
    """
    profile = (builder or build_default_pc_profile)()
    try:
        write_pc_profile(profile, path)
    except OSError:
        # Boot continues with the in-memory profile; nothing is cached on
        # disk this session, which costs a rescan next boot, not correctness.
        pass
    return profile
