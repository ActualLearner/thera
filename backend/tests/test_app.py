"""The built app from end to end: window, shell, backend and a real desktop.

Run with `scripts/check app`, which says which build THERA_APP points to.
"""

import asyncio
import json
import os
import re
import signal
import sqlite3
from collections.abc import AsyncIterator
from contextlib import closing, suppress
from functools import partial
from pathlib import Path

import pytest
from Xlib import X, error
from Xlib.display import Display

from tests.pretend import PretendServer, until
from thera.desktop.keyboard import Chord
from thera.desktop.model import Window
from thera.desktop.x11 import X11

pytestmark = pytest.mark.app

SUMMON = Chord("space", frozenset({"Control_L"}))


class RunningApp:
    def __init__(self, home: Path, folder: Path) -> None:
        self._folder = folder
        self._program = os.environ["THERA_APP"]
        self._environment = {
            **os.environ,
            "THERA_HOME": str(folder),
            "THERA_AUDIO_COMMAND": str(home / "microphone.sh"),
        }
        self.screen = X11(os.environ["DISPLAY"])
        self._display = Display()

    async def start(self, *arguments: str) -> asyncio.subprocess.Process:
        return await asyncio.create_subprocess_exec(
            self._program, *arguments, env=self._environment
        )

    def is_shown(self, title: str) -> bool:
        """Whether one of Thera's own windows is on the screen."""
        return title in self._windows("_NET_CLIENT_LIST")

    def has_focus(self, title: str) -> bool:
        return title in self._windows("_NET_ACTIVE_WINDOW")

    async def close_window(self, title: str) -> bool:
        identifier = self._windows("_NET_CLIENT_LIST")[title]
        return await self.screen.close_window(Window(identifier, "thera", title))

    def _windows(self, listed: str) -> dict[str, int]:
        """The visible windows that a property of the root window lists, by their titles."""
        root = self._display.screen().root
        found = root.get_full_property(self._display.intern_atom(listed), X.AnyPropertyType)
        windows = {}
        for identifier in found.value if found else []:
            window = self._display.create_resource_object("window", identifier)
            with suppress(error.XError):  # it has just closed
                if window.get_attributes().map_state == X.IsViewable:
                    windows[str(window.get_wm_name())] = identifier
        return windows

    def outcomes(self) -> list[tuple[str, str]]:
        with closing(sqlite3.connect(self._folder / "history.db")) as database:
            return database.execute("SELECT goal, state FROM turns").fetchall()

    def close(self) -> None:
        self.screen.close()
        self._display.close()


@pytest.fixture
async def app(home: Path, tmp_path: Path, server: PretendServer) -> AsyncIterator[RunningApp]:
    if "THERA_APP" not in os.environ:
        pytest.fail("run this with scripts/check app")
    settings = {"planner_url": await server.start()}
    (tmp_path / "settings.json").write_text(json.dumps(settings))
    (tmp_path / "keys.json").write_text(json.dumps({"speech": "made-up"}))
    microphone = home / "microphone.sh"
    microphone.write_text("#!/bin/sh\necho $$ > ~/microphone\nexec cat /dev/zero\n")
    microphone.chmod(0o755)
    app = RunningApp(home, tmp_path)
    yield app
    app.close()


async def test_from_a_typed_goal_to_the_tray(
    app: RunningApp, home: Path, server: PretendServer
) -> None:
    server.plans = [
        {
            "reply": "Writing it down.",
            "steps": [
                {"action": "open_app", "target": "Notebook"},
                {"action": "type_text", "target": "hello\n"},
            ],
        }
    ]
    process = await app.start()
    await until(lambda: app.has_focus("Thera"), 30)
    await asyncio.sleep(2)  # the page has to load before it takes keys
    assert app.screen.windows() == []  # its own window is not one to act on

    goal = "write hello in my notebook and press enter"
    await app.screen.type(f"{goal}\n")
    notebook = home / "notebook"
    await until(lambda: notebook.exists() and notebook.read_text() == "hello\n", 20)
    await until(lambda: app.outcomes() == [(goal, "done")])

    # From another window, the shortcut brings up the chip and opens the microphone.
    assert not app.is_shown("Thera chip")
    await app.screen.press(SUMMON)
    await until(lambda: app.has_focus("Thera chip") and (home / "microphone").exists())
    listener = int((home / "microphone").read_text())
    await app.screen.press(Chord("Escape"))
    await until(lambda: not app.is_shown("Thera chip") and not is_alive(listener))
    await until(lambda: app.has_focus("Notebook"))

    # Closing the window only hides it, and a second start only calls the first one.
    assert await app.close_window("Thera")
    for arguments, title in (["--listen"], "Thera chip"), ([], "Thera"):
        second = await app.start(*arguments)
        assert await asyncio.wait_for(second.wait(), 10) == 0
        await until(partial(app.is_shown, title))

    # The backend never outlives the shell, however that ends. (An AppImage has a launcher
    # around the shell, so the shell is whoever started the backend.)
    [(backend, shell)] = [
        (pid, parent) for pid, parent in descendants(process.pid) if is_backend(pid)
    ]
    os.kill(shell, signal.SIGKILL)
    await until(lambda: not is_alive(backend))
    await asyncio.wait_for(process.wait(), 10)


#: A process can end before its files in /proc are opened, or between opening and reading them.
GONE = (FileNotFoundError, ProcessLookupError)


def descendants(pid: int) -> list[tuple[int, int]]:
    """Every process below this one, each with its parent."""
    found = []
    with suppress(*GONE):
        for task in Path(f"/proc/{pid}/task").iterdir():
            for child in map(int, (task / "children").read_text().split()):
                found += [(child, pid), *descendants(child)]
    return found


def is_backend(pid: int) -> bool:
    with suppress(*GONE):
        command = Path(f"/proc/{pid}/cmdline").read_bytes()
        return re.search(rb"thera-backend|-m\0thera", command) is not None
    return False


def is_alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except GONE:
        return False
