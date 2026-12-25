"""Moves: steps whose targets have been looked up and admitted by the policy.

A `Step` is text from a model. A move names a real app, a parsed URL, an existing file. Only
moves are carried out, and every label shown to the user is written here from the move itself,
never by the model.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from thera.desktop.keyboard import Chord
from thera.desktop.model import App, Window

WindowChange = Literal["focus", "close", "minimize", "maximize", "left", "right"]


@dataclass(frozen=True)
class OpenApp:
    app: App

    @property
    def label(self) -> str:
        return f"Open {self.app.name}"


@dataclass(frozen=True)
class OpenUrl:
    url: str
    host: str

    @property
    def label(self) -> str:
        # The host decides whom to trust, so it is never cut.
        before, host, rest = self.url.partition(self.host)
        return f"Open {before.removeprefix('https://')}{host}{_clip(rest.rstrip('/'), 80)}"


@dataclass(frozen=True)
class OpenPath:
    path: Path
    shown: str

    @property
    def label(self) -> str:
        return f"Open {self.shown}"


@dataclass(frozen=True)
class ChangeWindow:
    change: WindowChange
    #: None means the window the latest step opened or focused.
    window: Window | None

    @property
    def label(self) -> str:
        name = _clip(self.window.title, 60) if self.window else "that window"
        return {
            "focus": f"Switch to {name}",
            "close": f"Close {name}",
            "minimize": f"Minimize {name}",
            "maximize": f"Maximize {name}",
            "left": f"Move {name} to the left half",
            "right": f"Move {name} to the right half",
        }[self.change]


@dataclass(frozen=True)
class TypeText:
    text: str

    @property
    def label(self) -> str:
        # Never cut: the user may be approving this.
        text = self.text.rstrip("\n")
        enter = ", then press Enter" if text != self.text else ""
        return f"Type “{text.replace('\n', ' ⏎ ')}”{enter}"


@dataclass(frozen=True)
class PressKeys:
    chord: Chord

    @property
    def label(self) -> str:
        return f"Press {self.chord.label}"


@dataclass(frozen=True)
class RunCommand:
    argv: tuple[str, ...]
    #: As the plan wrote it, with ~ for the home folder.
    shown: str

    @property
    def label(self) -> str:
        return f"Run {self.shown}"


Move = OpenApp | OpenUrl | OpenPath | ChangeWindow | TypeText | PressKeys | RunCommand


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[: limit - 1]}…"
