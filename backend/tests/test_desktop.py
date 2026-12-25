"""Real windows, a real window manager and real key events, on a virtual desktop.

Run with `scripts/check desktop`. Without the virtual desktop these tests refuse to start:
they would type into whatever window you are using.
"""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from Xlib.display import Display

from tests.world import FakePlanner, plan
from thera.desktop.keyboard import parse_chord
from thera.desktop.model import App, Snapshot, Window
from thera.desktop.session import DesktopSession, Hands
from thera.desktop.x11 import X11
from thera.engine import Engine
from thera.errors import StepFailed
from thera.history import HistoryStore
from thera.moves import ChangeWindow, OpenApp, OpenPath, OpenUrl, PressKeys, TypeText
from thera.protocol import Notice, Queue, Turn

pytestmark = pytest.mark.desktop

#: Name, categories, and a script that gets the opened address as "$1".
APPS = [
    (
        "Notebook",
        "Utility",
        "exec xterm -name notebook -class Notebook -T Notebook -e sh -c 'cat > ~/notebook'",
    ),
    ("Shell", "TerminalEmulator", "exec xterm -class Shell -T Shell"),
    ("Browser", "Network", 'echo "$1" >> ~/visited; exec xterm -class Browser -T "Page $1"'),
]


@pytest.fixture
def home() -> Path:
    if not os.environ.get("THERA_VIRTUAL_DESKTOP"):
        pytest.fail("these tests press keys; run them with scripts/check desktop")
    home = Path(os.environ["HOME"])
    entries = home / ".local/share/applications"
    entries.mkdir(parents=True, exist_ok=True)
    for name, categories, command in APPS:
        script = home / f"{name.lower()}.sh"
        script.write_text(f"#!/bin/sh\n{command}\n")
        script.chmod(0o755)
        (entries / f"{name.lower()}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={name}\nExec={script} %u\n"
            f"Categories={categories};\nMimeType=x-scheme-handler/https;inode/directory;\n"
        )
    (home / ".config").mkdir(exist_ok=True)
    (home / ".config/mimeapps.list").write_text(
        "[Default Applications]\n"
        "x-scheme-handler/https=browser.desktop\ninode/directory=browser.desktop\n"
    )
    for leftover in ("notebook", "visited"):
        (home / leftover).unlink(missing_ok=True)
    return home


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - another process has to act
            await asyncio.sleep(0.03)


class Bench:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.session = DesktopSession()
        #: A second connection, to see what the first one did.
        self.screen = X11(os.environ["DISPLAY"])
        self.raw = Display()

    async def start(self, *apps: str) -> tuple[Snapshot, Hands]:
        """Open apps, the last one in front, and look at the desktop."""
        for app in apps:
            await self.hands.do(OpenApp(self.app(app)), then_uses_window=True)
        snapshot = await self.session.snapshot()
        return snapshot, self.session.begin(snapshot)

    async def prepare(self) -> None:
        self.apps = await self.session.snapshot()
        self.hands = self.session.begin(self.apps)

    def app(self, name: str) -> App:
        app = self.apps.find_app(name)
        assert app is not None
        return app

    def text(self, name: str) -> str:
        file = self.home / name
        return file.read_text() if file.exists() else ""

    def area(self, window: Window) -> tuple[int, int]:
        """The left edge and the width of a window, with its frame."""
        resource = self.raw.create_resource_object("window", window.id)
        corner = self.raw.screen().root.translate_coords(resource, 0, 0)
        return corner.x, resource.get_geometry().width

    async def end(self) -> None:
        for window in self.screen.windows():
            self.raw.create_resource_object("window", window.id).kill_client()
        self.raw.sync()
        await until(lambda: not self.screen.windows())
        self.session.close()
        self.screen.close()
        self.raw.close()


@pytest.fixture
async def bench(home: Path) -> AsyncIterator[Bench]:
    bench = Bench(home)
    assert bench.session.no_control == ""
    await bench.prepare()
    yield bench
    await bench.end()


async def test_the_desktop_is_seen_topmost_window_first(bench: Bench) -> None:
    snapshot, _ = await bench.start("Notebook", "Shell")
    assert [(w.title, w.is_terminal) for w in snapshot.windows.values()] == [
        ("Shell", True),
        ("Notebook", False),
    ]
    assert snapshot.defaults["web browser"] == "Browser"
    assert snapshot.defaults["terminal"] == "Shell"


async def test_text_arrives_as_written_on_any_layout(bench: Bench) -> None:
    text = 'Hello, World! ~/$x "é" ሰላም 100% {a|b} \\ @home €5 😀'
    _, hands = await bench.start("Notebook")
    await hands.do(TypeText(f"{text}\n\tsecond line\n"))
    await until(lambda: bench.text("notebook").count("\n") == 2)
    assert bench.text("notebook") == f"{text}\n\tsecond line\n"


async def test_text_goes_to_the_window_of_the_plan_even_if_another_is_in_front(
    bench: Bench,
) -> None:
    _, hands = await bench.start("Notebook")
    await bench.hands.do(OpenApp(bench.app("Shell")), then_uses_window=True)
    assert bench.screen.active() != hands.window.id if hands.window else False
    await hands.do(TypeText("for the notebook\n"))
    await until(lambda: bench.text("notebook") == "for the notebook\n")


async def test_keys_reach_the_window(bench: Bench) -> None:
    _, hands = await bench.start("Notebook")
    await hands.do(TypeText("abc"))
    for keys in ("backspace", "shift+d", "enter"):
        chord = parse_chord(keys)
        assert chord is not None
        await hands.do(PressKeys(chord))
    await until(lambda: bench.text("notebook") == "abD\n")


async def test_windows_move_and_change(bench: Bench) -> None:
    snapshot, hands = await bench.start("Notebook", "Shell")
    shell, notebook = snapshot.windows.values()
    await hands.do(ChangeWindow("maximize", notebook))
    assert bench.area(notebook)[1] > 1200
    await hands.do(ChangeWindow("right", None))  # the latest one, still the notebook
    left, width = bench.area(notebook)
    assert left >= 640
    assert 600 < width <= 640
    await hands.do(ChangeWindow("left", shell))
    assert bench.area(shell)[0] < 20
    await hands.do(ChangeWindow("focus", notebook))
    assert bench.screen.active() == notebook.id
    await hands.do(ChangeWindow("minimize", notebook))
    assert bench.screen.windows()[-1] == notebook
    await hands.do(ChangeWindow("focus", notebook))
    assert bench.screen.windows()[0] == notebook
    await hands.do(ChangeWindow("close", notebook))
    assert [window.title for window in bench.screen.windows()] == ["Shell"]
    with pytest.raises(StepFailed):
        await hands.do(ChangeWindow("focus", notebook))


async def test_links_and_folders_open_in_the_default_app(bench: Bench) -> None:
    _, hands = await bench.start()
    url = "https://example.org/a?b=c&d='$(touch%20pwned)'"
    await hands.do(OpenUrl(url, "example.org"), then_uses_window=True)
    assert hands.window is not None
    assert hands.window.title.startswith("Page https://example.org")
    await hands.do(OpenPath(bench.home, "~"))
    await until(lambda: bench.text("visited").count("\n") == 2)
    assert bench.text("visited").splitlines()[0] == url


async def test_a_whole_goal_with_a_question(bench: Bench) -> None:
    turns: list[Turn] = []

    def emit(event: Turn | Queue | Notice) -> None:
        if isinstance(event, Turn):
            turns.append(event)

    steps = plan(("open_app", "Shell"), ("type_text", "echo done > ~/visited\n"))
    history = HistoryStore(bench.home / "history.db")
    engine = Engine(planner=FakePlanner(steps), desktop=bench.session, history=history, emit=emit)
    engine.submit("write done to the visited file")
    await until(lambda: turns[-1].state == "asking" if turns else False)
    assert bench.screen.windows() == []
    engine.answer(turns[-1].id, True)
    await until(lambda: bench.text("visited") == "done\n")
    await until(lambda: turns[-1].state == "done")
    history.close()


@pytest.mark.filterwarnings("ignore:Exception ignored in. <socket")  # python-xlib leaves it open
async def test_without_a_display_or_on_wayland_the_reason_is_given(home: Path) -> None:
    for environment, words in (
        ({}, "cannot reach your screen"),
        ({"DISPLAY": ":987"}, "cannot reach your screen"),
        ({"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": os.environ["DISPLAY"]}, "Wayland"),
    ):
        session = DesktopSession({"HOME": str(home), **environment})
        snapshot = await session.snapshot()
        assert words in snapshot.no_control
        assert snapshot.windows == {}
        assert snapshot.apps
        session.close()
