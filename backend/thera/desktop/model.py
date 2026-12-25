"""What Thera knows about the desktop while it plans and carries out one goal."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class App:
    """An installed application, from its .desktop file."""

    name: str
    desktop_file: Path
    is_terminal: bool = False
    #: What its windows are likely to call themselves (WM_CLASS), lower case.
    window_classes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Window:
    """An open window. `title` is written by whoever made the page or file: untrusted."""

    id: int
    app: str
    title: str
    is_terminal: bool = False


@dataclass(frozen=True)
class Snapshot:
    """The desktop when a plan was requested. Thera's own windows are left out."""

    apps: dict[str, App] = field(default_factory=dict)
    #: By the short reference the planner uses ("w1"), topmost first.
    windows: dict[str, Window] = field(default_factory=dict)
    #: Why windows and keys are out of reach, or "" when they work.
    no_control: str = ""
    home: Path = Path("/nonexistent")
    #: Folders worth naming, as "~/Downloads".
    folders: tuple[str, ...] = ()
    defaults: dict[str, str] = field(default_factory=dict)

    @property
    def active(self) -> Window | None:
        """The window the user was in before turning to Thera."""
        return next(iter(self.windows.values()), None)

    def find_app(self, name: str) -> App | None:
        wanted = name.casefold().strip()
        by_name = {app.name.casefold(): app for app in self.apps.values()}
        if wanted in by_name:
            return by_name[wanted]
        close = [
            app
            for key, app in by_name.items()
            if len(wanted) > 2 and (wanted in key or key in wanted)
        ]
        return min(close, key=lambda app: len(app.name)) if close else None
