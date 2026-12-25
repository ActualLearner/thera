"""A made-up desktop for tests, and stand-ins for the parts that leave the process."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from dataclasses import replace
from pathlib import Path

from thera.desktop.model import App, Snapshot, Window
from thera.errors import StepFailed
from thera.moves import ChangeWindow, Move, OpenApp
from thera.plan import Action, Plan, Step
from thera.planner import Attempt
from thera.protocol import Turn

FIREFOX = App("Firefox", Path("/apps/firefox.desktop"), window_classes=frozenset({"firefox"}))
TERMINAL = App("Konsole", Path("/apps/konsole.desktop"), is_terminal=True)
NOTES = App("Notes", Path("/apps/notes.desktop"), window_classes=frozenset({"notes"}))

NOTES_WINDOW = Window(11, "notes", "Shopping list")
FIREFOX_WINDOW = Window(12, "firefox", "Weekly offers - shop.example.net")
TERMINAL_WINDOW = Window(13, "konsole", "~ : bash", is_terminal=True)


def snapshot(*windows: Window, home: Path = Path("/nonexistent"), no_control: str = "") -> Snapshot:
    apps = {"firefox": FIREFOX, "konsole": TERMINAL, "notes": NOTES}
    refs = {f"w{number}": window for number, window in enumerate(windows, 1)}
    return Snapshot(apps=apps, windows=refs, home=home, no_control=no_control)


def plan(*steps: tuple[Action, str], reply: str = "On it.") -> Plan:
    return Plan(reply, [Step(action, target) for action, target in steps])


class FakePlanner:
    """Gives out prepared plans in order, and remembers what it was asked."""

    def __init__(self, *plans: Plan | Exception) -> None:
        self.plans = list(plans)
        self.goals: list[str] = []
        self.attempts: list[Attempt | None] = []
        self.earlier: list[list[Turn]] = []

    async def plan(
        self,
        goal: str,
        snapshot: Snapshot,
        earlier: Sequence[Turn] = (),
        attempt: Attempt | None = None,
    ) -> Plan:
        self.goals.append(goal)
        self.attempts.append(attempt)
        self.earlier.append(list(earlier))
        answer = self.plans.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class FakeDesktop:
    """Records moves instead of making them."""

    def __init__(self, *windows: Window) -> None:
        self.shown = snapshot(*windows)
        self.done: list[Move] = []
        #: Moves that fail, by label, once each.
        self.failing: dict[str, str] = {}
        #: The window that shows up when an app opens.
        self.opens = NOTES_WINDOW

    async def snapshot(self) -> Snapshot:
        return self.shown

    def begin(self, snapshot: Snapshot) -> "FakeHands":
        return FakeHands(self, snapshot.active)


class FakeHands:
    def __init__(self, desktop: FakeDesktop, window: Window | None) -> None:
        self._desktop = desktop
        self.window = window

    async def do(self, move: Move, *, then_uses_window: bool = False) -> str:
        if reason := self._desktop.failing.pop(move.label, ""):
            raise StepFailed(reason)
        self._desktop.done.append(move)
        if isinstance(move, OpenApp):
            opened = self._desktop.opens
            terminal = opened.is_terminal or move.app.is_terminal
            self.window = replace(opened, is_terminal=terminal) if then_uses_window else None
        elif isinstance(move, ChangeWindow) and move.window:
            self.window = move.window
        return ""


async def sound(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        await asyncio.sleep(0)  # a recorder makes us wait for every frame
        yield part
