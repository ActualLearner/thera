"""The one object the engine uses to look at the desktop and act on it."""

import asyncio
import os
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import assert_never

from thera.desktop.apps import default_apps, open_with_desktop, scan_apps, terminal_classes
from thera.desktop.commands import run_command
from thera.desktop.model import App, Snapshot, Window
from thera.desktop.x11 import X11
from thera.errors import StepFailed
from thera.moves import (
    ChangeWindow,
    Move,
    OpenApp,
    OpenPath,
    OpenUrl,
    PressKeys,
    RunCommand,
    TypeText,
)

WAYLAND = (
    "This is a Wayland session, which does not let programs move windows or send keys to "
    "each other. Log in to an X11 session for that; opening apps, links and files works here."
)
NO_DISPLAY = "Thera cannot reach your screen (no X11 display)."
_FOLDERS = ("Desktop", "Documents", "Downloads", "Music", "Pictures", "Videos", "Projects")
_APPS_FRESH_S = 60.0


class DesktopSession:
    """Looks at the desktop and carries out moves on it."""

    def __init__(self, environment: Mapping[str, str] = os.environ) -> None:
        self._x11: X11 | None = None
        self.no_control = ""
        self._environment = environment
        self._home = Path(environment.get("HOME") or Path.home())
        self._apps: dict[str, App] = {}
        self._defaults: dict[str, str] = {}
        self._scanned = 0.0
        self._connect()

    def _connect(self) -> None:
        if self._environment.get("WAYLAND_DISPLAY") or (
            self._environment.get("XDG_SESSION_TYPE") == "wayland"
        ):
            self.no_control = WAYLAND
            return
        name = self._environment.get("DISPLAY")
        if not name:
            self.no_control = NO_DISPLAY
            return
        try:
            self._x11 = X11(name)
            self.no_control = ""
        except StepFailed as failure:
            self.no_control = str(failure)
        except Exception:  # noqa: BLE001 - python-xlib raises many kinds, all meaning the same
            self.no_control = NO_DISPLAY

    async def snapshot(self) -> Snapshot:
        """What is installed and open right now."""
        if not self._apps or time.monotonic() - self._scanned > _APPS_FRESH_S:
            self._apps = await asyncio.to_thread(scan_apps)
            self._defaults = await default_apps(self._apps)
            self._scanned = time.monotonic()
            if self._x11 is not None:
                self._x11.terminal_classes = terminal_classes(self._apps)
        if self._x11 is None and self.no_control != WAYLAND:
            self._connect()
        windows = self._x11.windows() if self._x11 else []
        return Snapshot(
            apps=self._apps,
            windows={f"w{number}": window for number, window in enumerate(windows, 1)},
            no_control=self.no_control,
            home=self._home,
            folders=tuple(f"~/{name}" for name in _FOLDERS if (self._home / name).is_dir()),
            defaults=self._defaults,
        )

    def begin(self, snapshot: Snapshot) -> "Hands":
        """Start carrying out one plan."""
        return Hands(self._x11, snapshot)

    def close(self) -> None:
        if self._x11 is not None:
            self._x11.close()


class Hands:
    """Carries out the moves of one plan, remembering which window they led to."""

    def __init__(self, x11: X11 | None, snapshot: Snapshot) -> None:
        self._x11 = x11
        self._home = snapshot.home
        self._window = snapshot.active

    @property
    def window(self) -> Window | None:
        """The window that typed text would go to."""
        return self._window

    async def do(self, move: Move, *, then_uses_window: bool = False) -> str:
        """Carry out one move and return what there is to show for it, often nothing.

        `then_uses_window` says that a later step needs the window this one opens, so it is
        worth waiting for.
        """
        match move:
            case OpenApp(app=app):
                return await self._open(
                    "gio",
                    "launch",
                    str(app.desktop_file),
                    what=app.name,
                    app=app,
                    wait=then_uses_window,
                )
            case OpenUrl(url=url):
                return await self._open("xdg-open", url, what="The link", wait=then_uses_window)
            case OpenPath(path=path, shown=shown):
                return await self._open("xdg-open", str(path), what=shown, wait=then_uses_window)
            case ChangeWindow():
                return await self._change_window(move)
            case TypeText(text=text):
                await self._focus_target()
                await self._control().type(text)
                return ""
            case PressKeys(chord=chord):
                if not chord.is_global:
                    await self._focus_target()
                await self._control().press(chord)
                return ""
            case RunCommand(argv=argv):
                return await run_command(argv, self._home)
            case _ as unreachable:
                assert_never(unreachable)

    def _control(self) -> X11:
        if self._x11 is None:
            raise StepFailed(NO_DISPLAY)
        return self._x11

    async def _open(self, *argv: str, what: str, wait: bool, app: App | None = None) -> str:
        before = self._x11.windows() if self._x11 else []
        self._window = None
        await open_with_desktop(*argv, what=what)
        if wait and self._x11:
            self._window = await self._new_window(self._x11, before, app)
            if self._window is None:
                raise StepFailed(f"{what} opened no window that Thera could find.")
            if app is not None and app.is_terminal:
                self._window = replace(self._window, is_terminal=True)
        return ""

    async def _new_window(self, x11: X11, before: list[Window], app: App | None) -> Window | None:
        """Wait for the window an opened app, link or file shows up in.

        Usually that is a new one. Some apps bring an existing window forward or change its
        title instead, which counts once a new one has had time to appear.
        """
        known = {window.id: window for window in before}
        started = time.monotonic()
        while time.monotonic() - started < 15:
            await asyncio.sleep(0.1)
            windows = x11.windows()
            for window in windows:
                if window.id not in known and (app is None or _belongs(window, app)):
                    return window
            waited = time.monotonic() - started
            if waited > 1.5 and windows:
                top = windows[0]
                changed = top.id not in known or known[top.id].title != top.title
                raised = bool(before) and top.id != before[0].id
                if (changed or raised) if app is None else _belongs(top, app):
                    return top
            if waited > 8 and windows and windows[0].id not in known:
                return windows[0]
        return None

    async def _change_window(self, move: ChangeWindow) -> str:
        window = move.window or self._window
        if window is None:
            raise StepFailed("There is no window to act on.")
        x11 = self._control()
        match move.change:
            case "focus":
                await x11.focus(window)
                self._window = window
            case "minimize":
                await x11.minimize(window)
            case "maximize":
                await x11.maximize(window)
                self._window = window
            case "left" | "right":
                await x11.place(window, move.change)
                self._window = window
            case "close":
                if not await x11.close_window(window):
                    return "Still open. It may be asking you to save."
                if self._window == window:
                    self._window = next(iter(x11.windows()), None)
            case _ as unreachable:
                assert_never(unreachable)
        return ""

    async def _focus_target(self) -> None:
        if self._window is None:
            raise StepFailed("There is no window to type into.")
        x11 = self._control()
        if x11.active() != self._window.id:
            await x11.focus(self._window)


def _belongs(window: Window, app: App) -> bool:
    name = window.app.casefold()
    return any(name == known or known in name.split(".") for known in app.window_classes)
