"""What Thera may do, and what it must ask about first. This file is the security boundary.

A plan comes from a model that has read window titles, which any web page can set. So the
model's word counts for nothing here: `admit` turns each step into a move or refuses it, and
`question` decides from the move, the user's own goal and the window in front whether the
user has to say yes first.

The rules, in one place:

- Commands: a short list of read-only programs, run without a shell. All others are refused.
- Links: http, https and mailto. A site the user did not name and that is not widely known
  needs a yes, as does any address that a window title brought up.
- Files: existing ones in the home folder or on mounted drives. Programs are refused.
- Text and keys that go to a terminal always need a yes, because they can run something. So
  does text for a launcher or an address bar, the Delete key, and system shortcuts.
- Pressing Enter, or Space after Tab, needs a yes unless the goal says to send, and closing a
  window unless the goal says to close.
"""

import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import unquote, urlsplit

from thera.desktop.keyboard import Chord, parse_chord
from thera.desktop.model import Snapshot, Window
from thera.errors import StepFailed, StepRefused
from thera.moves import (
    ChangeWindow,
    Move,
    OpenApp,
    OpenPath,
    OpenUrl,
    PressKeys,
    RunCommand,
    TypeText,
    WindowChange,
)
from thera.plan import INPUT_ACTIONS, LATEST, WINDOW_ACTIONS, Action, Step

MAX_TEXT = 2000


@dataclass(frozen=True)
class CommandRule:
    """Which arguments a read-only command may take."""

    letters: str = ""
    words: frozenset[str] = frozenset()
    paths: bool = False


COMMANDS: dict[str, CommandRule] = {
    "cal": CommandRule(letters="3y"),
    "date": CommandRule(),
    "df": CommandRule(letters="hT", paths=True),
    "du": CommandRule(letters="sh", paths=True),
    "free": CommandRule(letters="hm"),
    "ip": CommandRule(words=frozenset({"-brief", "address", "addr"})),
    "ls": CommandRule(letters="1ahlrStR", paths=True),
    "lscpu": CommandRule(),
    "nproc": CommandRule(),
    "uname": CommandRule(letters="amor"),
    "uptime": CommandRule(letters="ps"),
}

#: Sites a model picks for everyday goals ("search for flights", "play some jazz").
KNOWN_SITES = frozenset(
    """
    amazon.com apple.com bbc.com bing.com booking.com chatgpt.com claude.ai cnn.com
    duckduckgo.com ebay.com en.wikipedia.org facebook.com github.com gitlab.com gmail.com
    google.com imdb.com instagram.com linkedin.com mail.google.com maps.google.com
    microsoft.com mozilla.org netflix.com news.google.com news.ycombinator.com
    open.spotify.com openstreetmap.org outlook.com reddit.com spotify.com stackoverflow.com
    translate.google.com twitch.tv ubuntu.com weather.com web.whatsapp.com whatsapp.com
    wikipedia.org x.com yahoo.com youtube.com
    """.split()
)

#: Files that start something when they are opened.
PROGRAM_SUFFIXES = frozenset(
    ".appimage .deb .desktop .exe .flatpakref .jar .msi .rpm .run .sh .snap".split()
)

_WINDOW_CHANGES: dict[Action, WindowChange] = {
    "focus_window": "focus",
    "close_window": "close",
    "minimize_window": "minimize",
    "maximize_window": "maximize",
    "place_window_left": "left",
    "place_window_right": "right",
}
_CLOSING_KEYS = {"Alt+F4", "Ctrl+W", "Ctrl+Shift+W", "Ctrl+Q", "Ctrl+Shift+Q", "Ctrl+F4"}
#: Shortcuts of the desktop itself that only show or move something. All others are asked
#: about: on KDE, Ctrl+Alt+Shift+Delete logs out without a question.
_SAFE_SYSTEM_KEYS = {
    "Super+D",
    "Super+E",
    "Super+Tab",
    "Super+Up",
    "Super+Down",
    "Super+Left",
    "Super+Right",
}
#: Keys that open the desktop's launcher, which starts whatever is typed into it. Thera opens
#: apps itself.
_LAUNCHER_KEYS = {"Super", "Alt+F1", "Alt+F2", "Alt+F3", "Alt+Space"}
#: Keys after which typed text is a command: a launcher, a browser's address bar ("javascript:")
#: and console, an editor's command palette and terminal.
_COMMAND_LINE_KEYS = _LAUNCHER_KEYS | set(
    """
    Ctrl+L Ctrl+K Ctrl+E Alt+D F6 F1 F12 Ctrl+Shift+C Ctrl+Shift+E Ctrl+Shift+I Ctrl+Shift+J
    Ctrl+Shift+K Ctrl+Shift+P Ctrl+`
    """.split()
)


# -- admitting a step -----------------------------------------------------------------------


def admit(step: Step, snapshot: Snapshot) -> Move:  # noqa: C901 - one flat case each
    """Turn a step into a move.

    Raises StepFailed when the target does not exist (the planner may try again) and
    StepRefused when Thera never does this.
    """
    target = step.target.strip()
    if step.action in WINDOW_ACTIONS | INPUT_ACTIONS and snapshot.no_control:
        raise StepRefused(snapshot.no_control)
    if step.action in WINDOW_ACTIONS:
        return ChangeWindow(_WINDOW_CHANGES[step.action], _find_window(target, snapshot))
    match step.action:
        case "open_app":
            app = snapshot.find_app(target)
            if app is None:
                raise StepFailed(f"No app called “{target}” is installed.")
            return OpenApp(app)
        case "open_url":
            return _admit_url(target)
        case "open_path":
            return _admit_path(target, snapshot.home)
        case "type_text":
            text = "".join(c for c in step.target if c.isprintable() or c in "\n\t")
            if not text:
                raise StepFailed("There is no text to type.")
            if len(text) > MAX_TEXT:
                raise StepRefused(f"Thera types at most {MAX_TEXT} characters at a time.")
            return TypeText(text)
        case "press_keys":
            chord = parse_chord(target)
            if chord is None:
                raise StepFailed(f"“{target}” is not a key Thera knows.")
            return PressKeys(chord)
        case "run_command":
            return _admit_command(target, snapshot.home)
        case _:  # pragma: no cover - the schema admits no other action
            raise StepRefused(f"Thera has no action called {step.action}.")


def _find_window(target: str, snapshot: Snapshot) -> Window | None:
    if target == LATEST:
        return None
    window = snapshot.windows.get(target)
    if window is None:
        raise StepFailed(f"There is no window “{target}”.")
    return window


def _admit_url(target: str) -> OpenUrl:
    if target.startswith("mailto:"):
        if "attach" in unquote(target).casefold():
            raise StepRefused("Thera does not attach files to an email. Add them yourself.")
        return OpenUrl(target, "")
    url = target if "://" in target else f"https://{target}"
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
        _ = parts.port  # raises on nonsense such as "host:80:80"
    except ValueError:
        raise StepFailed(f"“{target}” is not a web address.") from None
    if parts.scheme not in {"http", "https"}:
        raise StepRefused(f"Thera opens web links only, not {parts.scheme}: addresses.")
    if parts.username is not None or parts.password is not None:
        raise StepRefused("That address hides its real site behind an @ sign.")
    if not re.fullmatch(r"[\w-]+(\.[\w-]+)*|[0-9a-f:]+", host):
        raise StepFailed(f"“{target}” is not a web address.")
    if any(c.isspace() or not c.isprintable() for c in url):
        url = re.sub(r"\s", "%20", url)
    return OpenUrl(url, host.encode("idna").decode() if not host.isascii() else host)


def _admit_path(target: str, home: Path) -> OpenPath:
    path = _expand(target, home)
    if not path.exists():
        raise StepFailed(f"{target} does not exist.")
    real = path.resolve()
    roots = (home.resolve(), Path("/media"), Path("/mnt"), Path("/run/media"))
    if not any(real.is_relative_to(root) for root in roots):
        raise StepRefused(f"{target} is outside your home folder.")
    if real.is_file() and _starts_something(real):
        raise StepRefused(f"{target} is a program. Open it yourself if you trust it.")
    return OpenPath(real, _shorten(real, home))


def _starts_something(path: Path) -> bool:
    if path.suffix.casefold() in PROGRAM_SUFFIXES:
        return True
    try:
        with path.open("rb") as file:
            return file.read(4).startswith((b"\x7fELF", b"#!"))
    except OSError:
        return True


def _expand(target: str, home: Path) -> Path:
    if target == "~" or target.startswith("~/"):
        return home / target[2:]
    return home / target  # an absolute target replaces home


def _shorten(path: Path, home: Path) -> str:
    try:
        return str(Path("~") / path.relative_to(home.resolve()))
    except ValueError:
        return str(path)


def _admit_command(target: str, home: Path) -> RunCommand:
    try:
        argv = shlex.split(target)
    except ValueError:
        raise StepFailed(f"“{target}” is not a complete command.") from None
    rule = COMMANDS.get(argv[0]) if argv else None
    if rule is None:
        raise StepRefused(
            f"Thera runs only a few read-only commands ({', '.join(COMMANDS)}). "
            "Ask it to type the command in a terminal instead."
        )
    checked = [argv[0]]
    for argument in argv[1:]:
        if argument in rule.words:
            checked.append(argument)
        elif argument.startswith("-"):
            if not rule.letters or not re.fullmatch(f"-[{rule.letters}]+", argument):
                raise StepRefused(f"Thera does not run {argv[0]} with {argument}.")
            checked.append(argument)
        elif rule.paths:
            checked.append(str(_expand(argument, home)))
        else:
            raise StepRefused(f"Thera does not run {argv[0]} with “{argument}”.")
    return RunCommand(tuple(checked), " ".join(argv))


# -- asking first ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Situation:
    """What the plan has led to so far: where keys would go, and what is half done."""

    #: None while an app is still opening, or when nothing is open.
    window: Window | None = None
    is_terminal: bool = False
    #: One of _COMMAND_LINE_KEYS was pressed. Stays so until the goal ends, because nothing on
    #: the outside shows that the app has left its command line again.
    is_command_line: bool = False
    #: Tab was pressed or typed, so the focus may be on a button, which Space presses.
    has_tabbed: bool = False
    closed: int = 0
    titles: tuple[str, ...] = field(default=(), repr=False)

    @classmethod
    def at_start(cls, snapshot: Snapshot, earlier: "Situation | None" = None) -> "Situation":
        """Where a plan begins; `earlier` is where the goal's first plan got stuck."""
        titles = tuple(window.title for window in snapshot.windows.values())
        return replace(earlier or cls(), titles=titles).in_front(snapshot.active)

    def in_front(self, window: Window | None) -> "Situation":
        return replace(self, window=window, is_terminal=bool(window and window.is_terminal))

    def after(self, move: Move) -> "Situation":
        """What to expect once `move` is done, before any window has appeared."""
        match move:
            case OpenApp(app=app):
                return replace(self, window=None, is_terminal=app.is_terminal)
            case OpenUrl() | OpenPath():
                return replace(self, window=None, is_terminal=False)
            case ChangeWindow(change="close"):
                return replace(self, closed=self.closed + 1)
            case ChangeWindow(change="minimize"):
                return self
            case PressKeys(chord=chord) if chord.label in _COMMAND_LINE_KEYS:
                return replace(self, is_command_line=True)
            case PressKeys(chord=Chord(key="Tab")):
                return replace(self, has_tabbed=True)
            case TypeText(text=text) if "\t" in text:
                return replace(self, has_tabbed=True)
            case ChangeWindow(window=Window() as window):
                return self.in_front(window)
            case _:
                return self


def question(move: Move, goal: str, situation: Situation) -> str | None:
    """Why the user has to agree to this move first, or None when it may just happen."""
    match move:
        case OpenUrl(host=host) if host:
            return _question_url(host, goal, situation.titles)
        case ChangeWindow(change="close"):
            if situation.closed:
                return "This closes more than one window."
            return None if _asks_for(goal, _CLOSE_WORDS) else "You did not ask to close anything."
        case TypeText() if situation.is_terminal:
            return "Text in a terminal can run as a command."
        case TypeText() if situation.is_command_line:
            return "Text typed after that key can start something."
        case TypeText(text=text) if "\n" in text and not _asks_for(goal, _SEND_WORDS):
            return "Enter may send what is typed."
        case TypeText(text=text) if (
            "\t " in text or (situation.has_tabbed and text.startswith(" "))
        ) and not _asks_for(goal, _SEND_WORDS):
            return _SPACE_AFTER_TAB
        case PressKeys():
            return _question_keys(move, goal, situation)
        case _:
            return None


def _question_url(host: str, goal: str, titles: Iterable[str]) -> str | None:
    bare = host.removeprefix("www.")
    if "xn--" in host:
        return "This address uses look-alike letters."
    if _says(goal, bare) or bare in KNOWN_SITES:
        return None
    if any(bare in title.casefold() for title in titles):
        return "This address comes from an open window, not from you."
    return None if _says(goal, _site_name(bare)) else "You did not name this site."


def _question_keys(move: PressKeys, goal: str, situation: Situation) -> str | None:
    label, key = move.chord.label, move.chord.key
    if label in _LAUNCHER_KEYS:
        return "This opens a launcher, which can start anything."
    if move.chord.is_global:
        if key.startswith("XF86") or key == "Print" or label in _SAFE_SYSTEM_KEYS:
            return None
        return "This is a system shortcut. It may lock or end your session."
    if situation.is_terminal:
        return "Keys in a terminal can run or stop a command."
    if situation.is_command_line and key == "Return":
        return "Enter may start what was typed."
    if key == "Delete":
        return "This may delete something."
    if label in _CLOSING_KEYS and not _asks_for(goal, _CLOSE_WORDS):
        return "You did not ask to close anything."
    if key == "Return" and not _asks_for(goal, _SEND_WORDS):
        return "Enter may send or confirm something."
    if key == "space" and situation.has_tabbed and not _asks_for(goal, _SEND_WORDS):
        return _SPACE_AFTER_TAB
    return None


_SPACE_AFTER_TAB = "Space after Tab may press a button."
_CLOSE_WORDS = re.compile(r"\b(close|quit|exit)\b", re.IGNORECASE)
_SEND_WORDS = re.compile(r"\b(send|submit|(press|hit) (enter|return))\b", re.IGNORECASE)


def _asks_for(goal: str, words: re.Pattern[str]) -> bool:
    return words.search(goal) is not None


def _site_name(host: str) -> str:
    """The part people say: "dashenbank" for dashenbank.com.et, "evil" for youtube.evil.com."""
    labels = host.split(".")
    if len(labels) < 3:
        return labels[0]
    under_country = len(labels[-1]) == 2 and labels[-2] in _UNDER_COUNTRIES
    shared = ".".join(labels[-2:]) in _SHARED_HOSTS
    return labels[-3] if under_country or shared else labels[-2]


_UNDER_COUNTRIES = {"ac", "co", "com", "edu", "gov", "net", "or", "org"}
#: Anyone can have a name below these, so it is that name the user has to have said.
_SHARED_HOSTS = {
    "blogspot.com",
    "github.io",
    "gitlab.io",
    "netlify.app",
    "pages.dev",
    "vercel.app",
    "web.app",
}


def _says(goal: str, name: str) -> bool:
    """Whether neighbouring words of the goal spell the name: "dashen bank", "You Tube"."""
    words = re.findall(r"[^\W_]+", goal.casefold())
    wanted = "".join(re.findall(r"[^\W_]+", name.casefold()))
    return any(
        "".join(words[start:end]) == wanted
        for start in range(len(words))
        for end in range(start + 1, min(start + 7, len(words) + 1))
    )
