"""Live PC state — the cheap ``pc_state_snapshot()`` query (ADR-0006).

There is deliberately no persisted ``pc_state.json``: machine state is read
when a decision needs it. This module is the liveness half of deictic
resolution — "is the window I am about to touch still there?" — not a
general-purpose process monitor.

``wmctrl -lp`` is parsed behind an injected runner. The default runner is the
only place a real process is spawned; tests inject a callable and never touch
a display. When ``wmctrl`` is missing, times out, or returns unusable text the
snapshot says so in ``degraded_reason`` and claims nothing (A3). A corrupt
line is skipped, never guessed at.

``focused`` stays ``None`` in this build: reading ``_NET_ACTIVE_WINDOW`` would
be a second subprocess call, and no current caller needs it. ``None`` means
"unknown", not "no window focused".
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import Callable

#: ``wmctrl -lp`` runner: argv -> stdout text. Injected in tests.
Runner = Callable[[list[str]], str]

#: id, desktop (may be -1), pid, host, then the title (spaces allowed).
_WMCTRL_LP = re.compile(
    r"^(0x[0-9a-fA-F]+)\s+(-?\d+)\s+(-?\d+)\s+(\S+)\s*(.*)$"
)

_WMCTRL_TIMEOUT_S = 2.0


@dataclass(frozen=True)
class WindowSnapshot:
    """One top-level window as reported by ``wmctrl -lp``.

    ``app`` is not derived here: mapping a pid to an application name needs
    ``/proc`` inspection and is not required for liveness, which matches on
    window id or title.
    """

    window_id: str
    title: str
    pid: int | None = None
    app: str | None = None
    state: str = "unknown"


@dataclass(frozen=True)
class PcStateSnapshot:
    """Machine state at one instant.

    An empty ``windows`` tuple with a ``degraded_reason`` means the query
    failed; an empty tuple with no reason is a genuinely empty desktop.
    """

    windows: tuple[WindowSnapshot, ...]
    focused: str | None = None
    degraded_reason: str | None = None


def parse_wmctrl_lp(text: str) -> list[WindowSnapshot]:
    """Parse ``wmctrl -lp`` output, skipping lines that are not windows."""
    windows: list[WindowSnapshot] = []
    for line in text.splitlines():
        match = _WMCTRL_LP.match(line.strip())
        if match is None:
            continue
        window_id, _desktop, pid_text, _host, title = match.groups()
        try:
            pid = int(pid_text)
        except ValueError:
            pid = None
        if pid is not None and pid < 0:
            pid = None
        windows.append(WindowSnapshot(window_id=window_id, title=title.strip(), pid=pid))
    return windows


def _default_runner(argv: list[str]) -> str:
    completed = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        timeout=_WMCTRL_TIMEOUT_S,
        check=False,
    )
    if completed.returncode != 0:
        raise OSError(
            f"{argv[0]} exited {completed.returncode}: "
            f"{(completed.stderr or '').strip() or 'no stderr'}"
        )
    return completed.stdout


def pc_state_snapshot(runner: Runner | None = None) -> PcStateSnapshot:
    """Read the live window list.

    Data failures (missing binary, timeout, non-zero exit) become an empty
    snapshot with ``degraded_reason`` — callers must not treat it as evidence
    that the windows are gone. Only successful output is parsed.
    """
    run = runner or _default_runner
    try:
        text = run(["wmctrl", "-lp"])
    except Exception as exc:  # data/external failure: degrade, never raise
        return PcStateSnapshot(
            windows=(),
            focused=None,
            degraded_reason=f"wmctrl unavailable: {type(exc).__name__}: {exc}",
        )
    return PcStateSnapshot(windows=tuple(parse_wmctrl_lp(text)), focused=None)


__all__ = [
    "PcStateSnapshot",
    "WindowSnapshot",
    "parse_wmctrl_lp",
    "pc_state_snapshot",
]
