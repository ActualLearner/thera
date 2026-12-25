"""Installed applications, read from .desktop files, and how to open things with them."""

import asyncio
import configparser
import os
import subprocess
from collections.abc import Iterable
from pathlib import Path

from thera.desktop.environment import clean_environment
from thera.desktop.model import App
from thera.errors import StepFailed

#: Terminal emulators whose .desktop file may be missing or lack the category.
TERMINAL_CLASSES = frozenset(
    [
        "alacritty",
        "cool-retro-term",
        "foot",
        "ghostty",
        "gnome-terminal",
        "gnome-terminal-server",
        "guake",
        "kgx",
        "kitty",
        "konsole",
        "org.gnome.console",
        "org.gnome.ptyxis",
        "org.kde.konsole",
        "org.wezfurlong.wezterm",
        "ptyxis",
        "rxvt",
        "st",
        "terminator",
        "tilix",
        "urxvt",
        "xfce4-terminal",
        "xterm",
        "yakuake",
    ]
)

#: Everyday names for the programs the user has set as defaults, by MIME type.
_DEFAULT_TYPES = {
    "web browser": "x-scheme-handler/https",
    "file manager": "inode/directory",
    "email": "x-scheme-handler/mailto",
    "music and video": "video/mp4",
}


def data_dirs() -> list[Path]:
    """Where .desktop files live, the user's own first."""
    home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local/share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    extra = "/var/lib/flatpak/exports/share:/var/lib/snapd/desktop"
    paths = [
        home,
        f"{home}/flatpak/exports/share",
        *clean_environment({**os.environ, "XDG_DATA_DIRS": system})["XDG_DATA_DIRS"].split(":"),
        *extra.split(":"),
    ]
    return [Path(path) / "applications" for path in dict.fromkeys(paths) if path]


def scan_apps(directories: Iterable[Path] | None = None) -> dict[str, App]:
    """Every app a menu would show, by desktop id. An earlier directory wins."""
    apps: dict[str, App] = {}
    seen: set[str] = set()
    for directory in directories if directories is not None else data_dirs():
        for file in sorted(directory.rglob("*.desktop")):
            identifier = "-".join(file.relative_to(directory).parts)
            if identifier in seen:
                continue
            seen.add(identifier)
            app = read_app(file)
            if app is not None:
                apps[identifier] = app
    return apps


def read_app(file: Path) -> App | None:
    """Read one .desktop file; None when a menu would not show it."""
    parser = configparser.RawConfigParser(strict=False, delimiters=("=",))
    parser.optionxform = str  # type: ignore[assignment,method-assign] # keys are case-sensitive
    try:
        parser.read_string(file.read_text(encoding="utf-8", errors="replace"))
        entry = parser["Desktop Entry"]
    except (OSError, configparser.Error, KeyError):
        return None
    if entry.get("Type") != "Application" or not entry.get("Name"):
        return None
    if "true" in {entry.get("NoDisplay", "").lower(), entry.get("Hidden", "").lower()}:
        return None
    program = Path(entry.get("Exec", "").split(" ")[0].strip('"')).name
    names = {entry.get("StartupWMClass", ""), file.stem, file.stem.rpartition(".")[2], program}
    classes = frozenset(name.casefold() for name in names if name)
    return App(
        name=entry["Name"].strip(),
        desktop_file=file,
        is_terminal="TerminalEmulator" in entry.get("Categories", "").split(";")
        or bool(classes & TERMINAL_CLASSES),
        window_classes=classes,
    )


def terminal_classes(apps: dict[str, App]) -> frozenset[str]:
    """The window classes of every known and every installed terminal."""
    return TERMINAL_CLASSES.union(*(app.window_classes for app in apps.values() if app.is_terminal))


async def default_apps(apps: dict[str, App]) -> dict[str, str]:
    """The user's default programs, by everyday name."""
    found = await asyncio.gather(*(_query_default(mime) for mime in _DEFAULT_TYPES.values()))
    defaults = {
        what: apps[identifier].name
        for what, identifier in zip(_DEFAULT_TYPES, found, strict=True)
        if identifier in apps
    }
    terminals = [app.name for app in apps.values() if app.is_terminal]
    if terminals:
        defaults["terminal"] = terminals[0]
    return defaults


async def _query_default(mime: str) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            "xdg-mime",
            "query",
            "default",
            mime,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=clean_environment(),
        )
        output, _ = await asyncio.wait_for(process.communicate(), timeout=3)
    except (OSError, TimeoutError):
        return ""
    return output.decode(errors="replace").strip()


#: Openers still running. Checking on them now and then keeps them from turning into zombies.
_openers: list[subprocess.Popen[bytes]] = []


async def open_with_desktop(*argv: str, what: str) -> None:
    """Start `gio launch …` or `xdg-open …` and leave what it opens running.

    Some openers return at once and some stay for as long as the program does, so a second
    without an error counts as opened.
    """
    try:
        # Not asyncio's subprocess: that one kills the child when Thera quits.
        process = subprocess.Popen(  # noqa: ASYNC220 - returns at once
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=clean_environment(),
            start_new_session=True,
        )
    except OSError:
        raise StepFailed(f"{argv[0]} is missing, so {what} could not be opened.") from None
    _openers[:] = [*(opener for opener in _openers if opener.poll() is None), process]
    for _ in range(20):
        await asyncio.sleep(0.05)
        if process.poll() is not None:
            break
    if process.returncode:
        raise StepFailed(f"{what} could not be opened.")
