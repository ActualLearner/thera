"""Persistent X11 command sink (ticket 16).

`wmctrl`/`xdotool` are spawned once per action today. Each spawn pays process
startup, dynamic linking, and a fresh X11 connection before it can send the
same handful of protocol requests. This module owns the alternative: one
long-lived connection, addressed through a typed command union, with a pure
lifecycle FSM and an honest fallback to the spawn path when the connection is
not usable.

Latency: ticket 16's ``~1 ms`` pooled dispatch vs ``~30 ms`` per-spawn is a
**design target, not a measurement**. The numbers come from the ticket, not
from a probe on this repo's headless test box; live X11 latency is unverified
until a desktop session runs the benchmark.

Lifecycle (B6): ``Disconnected -> Connecting -> Ready -> Dead`` with one pure
``reduce(state, event, now)``. Side effects (opening/closing the connection)
are applied by :class:`X11ConnectionPool` *after* the reduce returns. ``Dead``
is terminal until :meth:`X11ConnectionPool.reset`; an action while dead falls
back to spawning the tool instead of retrying a broken connection on every
step.

Failure policy (A3/B5): a dead transport, a failed connect, or a command the
native adapter does not implement is **data/external failure** — it degrades to
``X11Unavailable(reason)`` so the controller can spawn the tool. An impossible
state transition is a **programmer error** and raises immediately (B5).
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, ClassVar, Protocol, assert_never, final

logger = logging.getLogger(__name__)


class X11Error(RuntimeError):
    """Base class for failures reported by a native X11 connection."""


class X11ConnectionError(X11Error):
    """The X connection is missing or no longer usable; the pool goes Dead."""


class X11UnsupportedError(X11Error):
    """The connection is healthy but cannot perform this command natively.

    The pool stays ``Ready``; only this command falls back to spawning.
    """


# --------------------------------------------------------------------------
# Typed commands (B3): one variant per native action, no raw dict in the seam
# --------------------------------------------------------------------------


class X11CommandTag(str, Enum):
    KEY = "key"
    TYPE = "type"
    MOVE_POINTER = "mousemove"
    CLICK = "click"
    CLICK_AT = "click_at"
    ACTIVATE = "activate"
    CLOSE = "close"
    MINIMIZE = "minimize"
    MAXIMIZE = "maximize"
    MOVE = "move"
    RESIZE = "resize"


@dataclass(frozen=True)
class X11Command:
    """Base of the command union; concrete variants carry the discriminator."""

    tag: ClassVar[X11CommandTag]


@dataclass(frozen=True)
class KeyPress(X11Command):
    """`xdotool key` — e.g. ``ctrl+s``."""

    keys: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.KEY


@dataclass(frozen=True)
class TypeText(X11Command):
    """`xdotool type` — type literal text."""

    text: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.TYPE


@dataclass(frozen=True)
class MovePointer(X11Command):
    """`xdotool mousemove` — absolute screen coordinates."""

    x: int
    y: int
    tag: ClassVar[X11CommandTag] = X11CommandTag.MOVE_POINTER


@dataclass(frozen=True)
class ClickButton(X11Command):
    """`xdotool click` — click the current pointer position."""

    button: int
    tag: ClassVar[X11CommandTag] = X11CommandTag.CLICK


@dataclass(frozen=True)
class ClickAt(X11Command):
    """`gui_click` — move to a grounded point and click once."""

    x: int
    y: int
    button: int = 1
    tag: ClassVar[X11CommandTag] = X11CommandTag.CLICK_AT


@dataclass(frozen=True)
class ActivateWindow(X11Command):
    """`wmctrl -a` / `xdotool windowactivate` — EWMH `_NET_ACTIVE_WINDOW`."""

    window: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.ACTIVATE


@dataclass(frozen=True)
class CloseWindow(X11Command):
    """`wmctrl -c` — EWMH `_NET_CLOSE_WINDOW`."""

    window: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.CLOSE


@dataclass(frozen=True)
class MinimizeWindow(X11Command):
    """`wmctrl -b add,hidden` — EWMH `_NET_WM_STATE`."""

    window: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.MINIMIZE


@dataclass(frozen=True)
class MaximizeWindow(X11Command):
    """`wmctrl -b add,maximized_*` — EWMH `_NET_WM_STATE`."""

    window: str
    tag: ClassVar[X11CommandTag] = X11CommandTag.MAXIMIZE


@dataclass(frozen=True)
class MoveWindow(X11Command):
    """`wmctrl -e` (move) — EWMH `_NET_MOVERESIZE_WINDOW`."""

    window: str
    x: int
    y: int
    tag: ClassVar[X11CommandTag] = X11CommandTag.MOVE


@dataclass(frozen=True)
class ResizeWindow(X11Command):
    """`wmctrl -e` (resize) — EWMH `_NET_MOVERESIZE_WINDOW`."""

    window: str
    width: int
    height: int
    tag: ClassVar[X11CommandTag] = X11CommandTag.RESIZE


X11CommandRequest = (
    KeyPress
    | TypeText
    | MovePointer
    | ClickButton
    | ClickAt
    | ActivateWindow
    | CloseWindow
    | MinimizeWindow
    | MaximizeWindow
    | MoveWindow
    | ResizeWindow
)


class X11Connection(Protocol):
    """The connection surface the pool owns.

    Implementations raise :class:`X11UnsupportedError` for a command they
    cannot do natively (pool stays Ready) and :class:`X11ConnectionError` when
    the connection itself is unusable (pool goes Dead).
    """

    def perform(self, command: X11CommandRequest) -> None: ...

    def close(self) -> None: ...


class X11CommandSink(Protocol):
    """What `LinuxController` needs from an injected X11 client."""

    def perform(self, command: X11CommandRequest) -> "X11AttemptResult": ...


# --------------------------------------------------------------------------
# Results (B3)
# --------------------------------------------------------------------------


class X11AttemptTag(str, Enum):
    PERFORMED = "performed"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class X11Attempt:
    """Base of the attempt union; concrete variants carry the discriminator."""

    tag: ClassVar[X11AttemptTag]


@dataclass(frozen=True)
@final
class X11Performed(X11Attempt):
    """The command was sent over the live connection."""

    tag: ClassVar[X11AttemptTag] = X11AttemptTag.PERFORMED


@dataclass(frozen=True)
@final
class X11Unavailable(X11Attempt):
    """The command was not performed; the caller must use the spawn path."""

    reason: str
    tag: ClassVar[X11AttemptTag] = X11AttemptTag.UNAVAILABLE


#: What one command attempt can produce. The spawn fallback decision belongs
#: to the caller (LinuxController), driven by the UNAVAILABLE variant (B3).
X11AttemptResult = X11Performed | X11Unavailable


# --------------------------------------------------------------------------
# Lifecycle FSM (B6)
# --------------------------------------------------------------------------


class X11StateTag(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    READY = "ready"
    DEAD = "dead"


@dataclass(frozen=True)
class X11State:
    """Base of the lifecycle union; concrete variants carry the discriminator."""

    tag: ClassVar[X11StateTag]


@dataclass(frozen=True)
@final
class Disconnected(X11State):
    """No connection is open; the next use may open one."""

    tag: ClassVar[X11StateTag] = X11StateTag.DISCONNECTED


@dataclass(frozen=True)
@final
class Connecting(X11State):
    """A connection is being opened."""

    tag: ClassVar[X11StateTag] = X11StateTag.CONNECTING


@dataclass(frozen=True)
@final
class Ready(X11State):
    """A live connection is available for commands."""

    connection: X11Connection
    connected_at: float
    tag: ClassVar[X11StateTag] = X11StateTag.READY


@dataclass(frozen=True)
@final
class Dead(X11State):
    """The connection failed; all commands fall back until an explicit reset."""

    reason: str
    died_at: float
    tag: ClassVar[X11StateTag] = X11StateTag.DEAD


X11Lifecycle = Disconnected | Connecting | Ready | Dead


@dataclass(frozen=True)
class X11Event:
    """Base of the event union accepted by :func:`reduce`."""


@dataclass(frozen=True)
@final
class ConnectRequested(X11Event):
    """A caller wants a connection."""


@dataclass(frozen=True)
@final
class ConnectionOpened(X11Event):
    """The opener returned a live connection."""

    connection: X11Connection


@dataclass(frozen=True)
@final
class ConnectionFailed(X11Event):
    """Opening the connection failed."""

    reason: str


@dataclass(frozen=True)
@final
class ConnectionLost(X11Event):
    """A command failed because the connection is gone."""

    reason: str


@dataclass(frozen=True)
@final
class CloseRequested(X11Event):
    """The owner is shutting the connection down."""


@dataclass(frozen=True)
@final
class ResetRequested(X11Event):
    """Allow a new connection attempt after the pool went Dead."""


X11EventType = (
    ConnectRequested
    | ConnectionOpened
    | ConnectionFailed
    | ConnectionLost
    | CloseRequested
    | ResetRequested
)


def reduce(state: X11Lifecycle, event: X11EventType, now: float) -> X11Lifecycle:
    """Pure lifecycle transition. No I/O, no clock reads, no side effects.

    ``now`` is only stored on the resulting state for observability. An
    impossible ``(state, event)`` pair is an internal invariant violation and
    raises ``AssertionError`` (B5); it is never a normal data path.
    """
    match (state, event):
        case (Disconnected(), ConnectRequested()):
            return Connecting()
        case (Disconnected(), CloseRequested()):
            return Disconnected()

        case (Connecting(), ConnectionOpened(connection=connection)):
            return Ready(connection=connection, connected_at=now)
        case (Connecting(), ConnectionFailed(reason=reason)):
            return Dead(reason=reason, died_at=now)
        case (Connecting(), CloseRequested()):
            return Disconnected()

        case (Ready(), ConnectionLost(reason=reason)):
            return Dead(reason=reason, died_at=now)
        case (Ready(), CloseRequested()):
            return Disconnected()

        case (Dead(), ResetRequested()):
            return Disconnected()
        case (Dead(), CloseRequested()):
            return Disconnected()

        case _:
            # Not every (state, event) pair is valid; the invalid pairs are the
            # pool's internal invariant violations (B5), not data, so they
            # crash here explicitly. A tuple pattern cannot be proven
            # exhaustive by mypy (mypy#13925), so assert_never is the wrong
            # tool at this site — the explicit raise is the honest form.
            raise AssertionError(
                f"impossible X11 lifecycle pair: {state!r} + {event!r}"
            )


# --------------------------------------------------------------------------
# Pool
# --------------------------------------------------------------------------


class X11ConnectionPool:
    """Own one long-lived connection and turn commands into labelled attempts.

    The opener is injected so tests need no X display, no socket, and no
    `python-xlib` install. Opening happens lazily on the first command and is
    serialized by the pool lock: the Executor is single-threaded for the
    hackathon, so two concurrent connects are not a supported shape.

    A command that the adapter cannot do natively leaves the pool ``Ready``
    (only that command falls back). A connection failure moves it to ``Dead``;
    every later command reports ``X11Unavailable`` and the controller spawns
    the tool **without retrying the broken connection**. :meth:`reset` is the
    explicit way back to ``Disconnected`` (e.g. after the desktop session
    reconnects).
    """

    def __init__(
        self,
        open_connection: Callable[[], X11Connection],
        *,
        clock: Callable[[], float] = time.perf_counter,
        log: Callable[[str], None] | None = None,
    ) -> None:
        if not callable(open_connection):
            raise ValueError(
                "open_connection must be callable, got "
                f"{type(open_connection).__name__}"
            )
        if not callable(clock):
            raise ValueError(f"clock must be callable, got {type(clock).__name__}")
        if log is not None and not callable(log):
            raise ValueError(f"log must be callable or None, got {type(log).__name__}")
        self._open = open_connection
        self._clock = clock
        self._log = log
        self._lock = threading.Lock()
        self._state: X11Lifecycle = Disconnected()

    @property
    def state(self) -> X11Lifecycle:
        with self._lock:
            return self._state

    def perform(self, command: X11CommandRequest) -> X11Attempt:
        """Send ``command`` over the live connection, or report unavailability.

        Never raises for transport/adapter failures (A3); an ``AssertionError``
        from an unhandled internal variant still propagates (B5). The returned
        attempt is the controller's signal to either trust the native path or
        spawn the original tool.
        """
        connection = self._acquire()
        if connection is None:
            state = self.state
            reason = state.reason if isinstance(state, Dead) else "no X11 connection"
            return X11Unavailable(reason=reason)

        try:
            connection.perform(command)
        except X11UnsupportedError as exc:
            self._note(f"native X11 path does not support this command: {exc}")
            return X11Unavailable(reason=str(exc))
        except AssertionError:
            # Exhaustiveness/bug signal from the adapter, not a dead transport.
            raise
        except Exception as exc:  # dead transport: fall back, never escape
            self._lose(str(exc))
            self._note(f"X11 connection lost: {exc}")
            return X11Unavailable(reason=str(exc))
        return X11Performed()

    def reset(self) -> None:
        """Allow a new connection attempt after a failure (Dead -> Disconnected)."""
        with self._lock:
            if isinstance(self._state, Dead):
                self._state = reduce(self._state, ResetRequested(), self._clock())
            elif not isinstance(self._state, Disconnected):
                raise AssertionError(
                    f"reset is only valid from Dead or Disconnected, not "
                    f"{type(self._state).__name__}"
                )

    def close(self) -> None:
        """Close the live connection and return to Disconnected."""
        with self._lock:
            previous = self._state
            self._state = reduce(previous, CloseRequested(), self._clock())
        if isinstance(previous, Ready):
            try:
                previous.connection.close()
            except Exception as exc:  # shutdown failure is data, not a crash
                self._note(f"failed to close the X11 connection: {exc}")

    def _acquire(self) -> X11Connection | None:
        with self._lock:
            state = self._state
            match state:
                case Ready(connection=connection):
                    return connection
                case Dead():
                    return None
                case Disconnected():
                    self._state = reduce(state, ConnectRequested(), self._clock())
                case Connecting():
                    raise AssertionError(
                        "X11 pool is Connecting while holding its own lock"
                    )
                case _ as unreachable:
                    assert_never(unreachable)

            try:
                connection = self._open()
            except AssertionError:
                # Policy (B5): an AssertionError from ANY external seam adapter
                # here, as in `perform`, is a logic bug, not a transport
                # failure — it propagates instead of retiring the native path
                # into the spawn fallback (L-6).
                raise
            except Exception as exc:
                self._state = reduce(
                    self._state, ConnectionFailed(str(exc)), self._clock()
                )
                self._note(f"could not open the X11 connection: {exc}")
                return None

            self._state = reduce(
                self._state, ConnectionOpened(connection), self._clock()
            )
            return connection

    def _lose(self, reason: str) -> None:
        with self._lock:
            if isinstance(self._state, Ready):
                self._state = reduce(
                    self._state, ConnectionLost(reason), self._clock()
                )

    def _note(self, message: str) -> None:
        if self._log is not None:
            self._log(message)
        else:
            logger.info(message)


__all__ = [
    "ActivateWindow",
    "ClickAt",
    "ClickButton",
    "CloseWindow",
    "Connecting",
    "ConnectionFailed",
    "ConnectionLost",
    "ConnectionOpened",
    "ConnectRequested",
    "Dead",
    "Disconnected",
    "KeyPress",
    "MaximizeWindow",
    "MinimizeWindow",
    "MovePointer",
    "MoveWindow",
    "Ready",
    "ResetRequested",
    "ResizeWindow",
    "TypeText",
    "X11Attempt",
    "X11Command",
    "X11CommandRequest",
    "X11CommandSink",
    "X11CommandTag",
    "X11Connection",
    "X11ConnectionError",
    "X11ConnectionPool",
    "X11Error",
    "X11Event",
    "X11EventType",
    "X11Lifecycle",
    "X11Performed",
    "X11State",
    "X11StateTag",
    "X11Unavailable",
    "X11UnsupportedError",
    "reduce",
]
