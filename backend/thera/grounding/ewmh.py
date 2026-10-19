"""EWMH / wmctrl rung of the grounding resolver.

This is the last fast rung before the Tier-2 vision tool (ADR-0005). It is
always available on X11 and covers window-management actions — minimize,
maximize, close, move — which have no DOM or accessibility representation of
their own: the "button" is drawn by the window manager's frame, not by the
app, so its position has to be *computed* from the frame extents rather than
looked up.

Everything that shells out is injectable (`runner`) so the module is testable
with no X display and no `wmctrl` binary present. Where a real command is
missing or fails, we raise `WmctrlError` with an actionable message.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

#: A subprocess runner: takes an argv list, returns stdout as text.
Runner = Callable[[list[str]], str]

#: Plausibility bounds for `wmctrl` geometry. X11 window coordinates are signed
#: 16-bit (`INT16`), so a real window origin lies within `[-32768, 32767]` —
#: a negative origin in that range is a normal multi-monitor setup, anything
#: outside it is corrupt data. Sizes are likewise 16-bit and must be positive.
_COORD_MIN = -32768
_COORD_MAX = 32767

#: Plausibility bound for `_NET_FRAME_EXTENTS`. A frame is a small pixel count
#: by construction; a titlebar/border larger than a 4K dimension is corrupt.
_EXTENT_MAX = 4096


def _default_runner(argv: list[str]) -> str:
    """Run `argv` via subprocess, raising `WmctrlError` on any failure."""
    import subprocess

    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except FileNotFoundError as exc:
        raise WmctrlError(
            f"{argv[0]!r} is not installed. Install it with your package manager "
            f"(e.g. `sudo apt install wmctrl x11-utils`) to use the EWMH grounding rung."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise WmctrlError(f"{argv[0]} timed out after 5s") from exc

    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        raise WmctrlError(
            f"{argv[0]} exited {completed.returncode}: {stderr or 'no stderr'}"
        )
    return completed.stdout


class WmctrlError(RuntimeError):
    """Raised when wmctrl/xprop is unavailable or fails."""


@dataclass(frozen=True)
class Window:
    """A top-level X11 window as reported by `wmctrl -lG`."""

    window_id: str
    x: int
    y: int
    width: int
    height: int
    title: str


@dataclass(frozen=True)
class FrameGeometry:
    """`_NET_FRAME_EXTENTS`: pixels the window manager draws around a client.

    The client window's (x, y) is the top-left of the *content*; the titlebar
    occupies `top` pixels above it and the borders occupy `left`/`right`/
    `bottom` pixels around it. Frame buttons therefore live outside the client
    rectangle, in the `top` strip.
    """

    left: int = 0
    right: int = 0
    top: int = 0
    bottom: int = 0


# --------------------------------------------------------------------------
# Plausibility (shared by the parsers and by the resolver's injected-client
# defense-in-depth checks, so the corrupt-data guard holds even when parsing is
# bypassed by a custom/degraded client)
# --------------------------------------------------------------------------


def within_coord_bounds(value: int) -> bool:
    """Whether a single X11 16-bit coordinate/offset is plausible."""
    return _COORD_MIN <= value <= _COORD_MAX


def is_plausible_window_geometry(x: int, y: int, width: int, height: int) -> bool:
    """Whether a `wmctrl` window rectangle could be a real window.

    Rejects zero/negative sizes and origins or sizes outside the X11 16-bit
    coordinate range. A *negative* origin inside the range is normal
    multi-monitor geometry and is accepted.
    """
    return (
        width > 0
        and height > 0
        and width <= _COORD_MAX
        and height <= _COORD_MAX
        and within_coord_bounds(x)
        and within_coord_bounds(y)
    )


def is_plausible_frame(extents: FrameGeometry) -> bool:
    """Whether every frame extent is a non-negative, non-absurd pixel count."""
    return all(
        0 <= value <= _EXTENT_MAX
        for value in (extents.left, extents.right, extents.top, extents.bottom)
    )


def is_plausible_point(x: int, y: int) -> bool:
    """Whether a computed screen point lies within the X11 coordinate range."""
    return within_coord_bounds(x) and within_coord_bounds(y)


#: Frame buttons we know how to compute, ordered left-to-right as they appear
#: in the titlebar on GNOME/KDE defaults. `close` therefore sits nearest the
#: right edge, then `maximize`, then `minimize`.
_FRAME_BUTTON_ORDER = ("minimize", "maximize", "close")


# --------------------------------------------------------------------------
# Parsing
# --------------------------------------------------------------------------


def parse_wmctrl_list(text: str) -> list[Window]:
    """Parse `wmctrl -lG` output.

    Columns are: window id, desktop, x, y, width, height, machine, title.
    The title is everything after the machine column and may contain spaces.

    Corrupt geometry claims nothing: a line whose width/height is not positive,
    or whose origin/size falls outside the X11 16-bit coordinate range, is
    skipped rather than turned into a fabricated window.
    """
    windows: list[Window] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 7)
        if len(parts) < 7:
            continue
        window_id, _desktop, x, y, width, height, _machine = parts[:7]
        title = parts[7] if len(parts) > 7 else ""
        try:
            x_i, y_i, width_i, height_i = int(x), int(y), int(width), int(height)
        except ValueError:
            # Not a geometry line we understand; skip rather than crash.
            continue
        if not is_plausible_window_geometry(x_i, y_i, width_i, height_i):
            continue
        windows.append(
            Window(
                window_id=window_id,
                x=x_i,
                y=y_i,
                width=width_i,
                height=height_i,
                title=title,
            )
        )
    return windows


def parse_frame_extents(text: str) -> FrameGeometry:
    """Parse `xprop _NET_FRAME_EXTENTS` output: `... = left, right, top, bottom`.

    Tolerates the `= ` prefix being absent (some callers pass just the value)
    and returns a zero frame for anything unparseable. Negative or absurd
    extents (beyond `_EXTENT_MAX`) are treated as unparseable and collapse to a
    zero frame, so a corrupt `xprop` reply claims nothing.
    """
    values = text.split("=", 1)[1].strip() if "=" in text else text.strip()
    if not values:
        return FrameGeometry()
    try:
        numbers = [int(part.strip()) for part in values.split(",")]
    except ValueError:
        return FrameGeometry()
    if len(numbers) != 4:
        return FrameGeometry()
    left, right, top, bottom = numbers
    frame = FrameGeometry(left=left, right=right, top=top, bottom=bottom)
    if not is_plausible_frame(frame):
        return FrameGeometry()
    return frame


# --------------------------------------------------------------------------
# Frame-button geometry
# --------------------------------------------------------------------------


def frame_button_point(
    window: Window,
    extents: FrameGeometry,
    button: str,
    *,
    button_size: int = 16,
    titlebar_button_gap: int = 4,
) -> tuple[int, int]:
    """Compute the centre of a frame button in *screen* coordinates.

    The frame buttons are drawn by the WM inside the titlebar strip that sits
    `extents.top` pixels above the client area. Their exact per-theme
    positions are not exposed by EWMH, so we approximate: each button is
    `button_size` wide, buttons sit *adjacent* to one another (centre spacing
    equals `button_size`), the strip is laid out right-to-left with `close`
    outermost, and the outermost button's right edge sits
    `titlebar_button_gap` pixels inside the frame's right edge.

    Args:
        window: client geometry from `wmctrl -lG` (content-area origin/size).
        extents: `_NET_FRAME_EXTENTS` for the same window.
        button: one of `"minimize"`, `"maximize"`, `"close"`.
        button_size: nominal button width in pixels (also the centre spacing).
        titlebar_button_gap: gap between the right frame edge and the close button.

    Returns:
        `(x, y)` screen coordinates of the button centre.

    Raises:
        ValueError: `button` is not a known frame button.
    """
    if button not in _FRAME_BUTTON_ORDER:
        raise ValueError(
            f"unknown frame button {button!r}; expected one of {_FRAME_BUTTON_ORDER}"
        )

    # Right edge of the drawn frame.
    frame_right = window.x + window.width + extents.right
    # Buttons are laid out right-to-left: the rightmost is the last entry of
    # _FRAME_BUTTON_ORDER, so distance from the right edge grows as the index
    # decreases.
    steps_from_right = len(_FRAME_BUTTON_ORDER) - 1 - _FRAME_BUTTON_ORDER.index(button)
    step = button_size
    centre_x = frame_right - titlebar_button_gap - (button_size // 2) - steps_from_right * step
    # Vertical centre of the titlebar strip, which lies entirely above the
    # client area's top edge.
    centre_y = window.y - (extents.top // 2)

    return centre_x, centre_y


#: Which frame buttons each recognized target phrase maps to.
_BUTTON_PHRASES: dict[str, str] = {
    "minimize": "minimize",
    "minimise": "minimize",
    "min": "minimize",
    "maximize": "maximize",
    "maximise": "maximize",
    "max": "maximize",
    "close": "close",
    "dismiss": "close",
    "quit": "close",
}


def match_frame_button(target: str) -> str | None:
    """Map a natural-language target to a frame button name, if it names one.

    Matches on word boundaries so "window" does not match "min", and
    "minimize this window" does.
    """
    words = {w.strip(".,!?'\"") for w in target.lower().split()}
    for word in words:
        if word in _BUTTON_PHRASES:
            return _BUTTON_PHRASES[word]
    return None


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------


class WmctrlClient:
    """Thin, injectable wrapper over `wmctrl` and `xprop`."""

    def __init__(self, runner: Runner | None = None) -> None:
        self._runner = runner or _default_runner

    def list_windows(self) -> list[Window]:
        return parse_wmctrl_list(self._run(["wmctrl", "-lG"]))

    def find_window(self, title_substring: str) -> Window | None:
        """Find a window whose title contains `title_substring` (case-insensitive).

        When several match (e.g. two terminals), the last one in `wmctrl`'s
        stacking order wins — that is the most recently raised/focused window,
        which is the one the user is most likely looking at.
        """
        needle = title_substring.lower()
        matches = [w for w in self.list_windows() if needle in w.title.lower()]
        return matches[-1] if matches else None

    def frame_extents(self, window: Window) -> FrameGeometry:
        """Read `_NET_FRAME_EXTENTS` for a window via `xprop`."""
        try:
            output = self._run(["xprop", "-id", window.window_id, "_NET_FRAME_EXTENTS"])
        except WmctrlError:
            # Some minimal WMs do not advertise frame extents; fall back to a
            # zero-frame assumption rather than failing the whole rung.
            return FrameGeometry()
        return parse_frame_extents(output)

    def _run(self, argv: list[str]) -> str:
        """Invoke the runner, normalising any failure into `WmctrlError`.

        A custom runner may raise bare `OSError`/`FileNotFoundError` (it shells
        out) or `WmctrlError` (already wrapped); both must surface as an
        actionable `WmctrlError` for the resolver to treat as a rung miss.
        """
        try:
            return self._runner(argv)
        except WmctrlError:
            raise
        except FileNotFoundError as exc:
            raise WmctrlError(
                f"{argv[0]!r} is not installed. Install it with your package manager "
                f"(e.g. `sudo apt install wmctrl x11-utils`) to use the EWMH grounding rung."
            ) from exc
        except OSError as exc:
            raise WmctrlError(f"{argv[0]} could not be run: {exc}") from exc
