"""Persistent X11 client: lifecycle FSM, pool, and controller integration.

Everything here runs without an X display or a socket. The connection is a
fake behind the injectable opener; the real `python-xlib` adapter is tested
separately against an injected namespace.
"""

from __future__ import annotations

from typing import get_args

import pytest

from thera.contracts import Step
from thera.execution.linux import LinuxController
from thera.execution.x11 import (
    ActivateWindow,
    ClickAt,
    ClickButton,
    CloseRequested,
    CloseWindow,
    Connecting,
    ConnectionFailed,
    ConnectionLost,
    ConnectionOpened,
    ConnectRequested,
    Dead,
    Disconnected,
    KeyPress,
    MaximizeWindow,
    MinimizeWindow,
    MovePointer,
    MoveWindow,
    Ready,
    ResetRequested,
    ResizeWindow,
    TypeText,
    X11CommandRequest,
    X11CommandTag,
    X11ConnectionError,
    X11ConnectionPool,
    X11EventType,
    X11Lifecycle,
    X11Performed,
    X11StateTag,
    X11Unavailable,
    X11UnsupportedError,
    reduce,
)

# --------------------------------------------------------------------------
# Fakes
# --------------------------------------------------------------------------


class FakeConnection:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.commands: list[X11CommandRequest] = []
        self.closed = False

    def perform(self, command: X11CommandRequest) -> None:
        if self.error is not None:
            raise self.error
        self.commands.append(command)

    def close(self) -> None:
        self.closed = True


class Opener:
    def __init__(self, *results: object) -> None:
        self.results = list(results)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class Sink:
    def __init__(self, attempt) -> None:
        self.attempt = attempt
        self.commands: list[X11CommandRequest] = []

    def perform(self, command: X11CommandRequest):
        self.commands.append(command)
        if isinstance(self.attempt, Exception):
            raise self.attempt
        return self.attempt


class Completed:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.stdout = ""
        self.stderr = ""


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, argv, timeout, env=None):
        self.calls.append(argv)
        return Completed()


# --------------------------------------------------------------------------
# Union shape (B3) + exhaustive reduce
# --------------------------------------------------------------------------

_STATE_VARIANTS: tuple[X11Lifecycle, ...] = (
    Disconnected(),
    Connecting(),
    Ready(connection=FakeConnection(), connected_at=0.0),
    Dead(reason="boom", died_at=0.0),
)

_COMMAND_VARIANTS: tuple[X11CommandRequest, ...] = (
    KeyPress(keys="ctrl+s"),
    TypeText(text="hello"),
    MovePointer(x=1, y=2),
    ClickButton(button=1),
    ClickAt(x=3, y=4),
    ActivateWindow(window="Chrome"),
    CloseWindow(window="Chrome"),
    MinimizeWindow(window="Chrome"),
    MaximizeWindow(window="Chrome"),
    MoveWindow(window="Chrome", x=5, y=6),
    ResizeWindow(window="Chrome", width=800, height=600),
)


def test_state_union_has_one_variant_per_discriminator():
    assert {type(v) for v in _STATE_VARIANTS} == set(get_args(X11Lifecycle))
    assert {v.tag for v in _STATE_VARIANTS} == set(X11StateTag)


def test_command_union_has_one_variant_per_discriminator():
    assert {type(v) for v in _COMMAND_VARIANTS} == set(get_args(X11CommandRequest))
    assert {v.tag for v in _COMMAND_VARIANTS} == set(X11CommandTag)


def test_event_union_covers_every_reduce_input():
    assert set(get_args(X11EventType)) == {
        ConnectRequested,
        ConnectionOpened,
        ConnectionFailed,
        ConnectionLost,
        CloseRequested,
        ResetRequested,
    }


def test_reduce_is_pure_and_repeatable():
    state = Disconnected()
    first = reduce(state, ConnectRequested(), now=1.0)
    second = reduce(state, ConnectRequested(), now=1.0)
    assert first == second == Connecting()
    assert state == Disconnected()


def test_reduce_walks_the_full_lifecycle():
    connection = FakeConnection()
    connecting = reduce(Disconnected(), ConnectRequested(), now=1.0)
    ready = reduce(connecting, ConnectionOpened(connection), now=2.0)
    assert ready == Ready(connection=connection, connected_at=2.0)
    dead = reduce(ready, ConnectionLost("socket closed"), now=3.0)
    assert dead == Dead(reason="socket closed", died_at=3.0)
    assert reduce(dead, ResetRequested(), now=4.0) == Disconnected()


def test_reduce_failed_connect_goes_dead():
    connecting = reduce(Disconnected(), ConnectRequested(), now=1.0)
    assert reduce(connecting, ConnectionFailed("no display"), now=2.0) == Dead(
        reason="no display", died_at=2.0
    )


@pytest.mark.parametrize(
    "state,event",
    [
        (Disconnected(), ConnectionOpened(FakeConnection())),
        (Disconnected(), ConnectionFailed("nope")),
        (Connecting(), ConnectionLost("nope")),
        (Ready(FakeConnection(), 0.0), ConnectionOpened(FakeConnection())),
        (Dead("x", 0.0), ConnectRequested()),
        (Dead("x", 0.0), ConnectionLost("x")),
        (Disconnected(), ResetRequested()),
    ],
)
def test_impossible_transitions_crash(state, event):
    with pytest.raises(AssertionError):
        reduce(state, event, now=0.0)


# --------------------------------------------------------------------------
# Pool
# --------------------------------------------------------------------------


def test_pool_opens_lazily_and_reuses_the_connection():
    connection = FakeConnection()
    opener = Opener(connection)
    pool = X11ConnectionPool(opener)

    assert pool.state == Disconnected()
    assert opener.calls == 0

    assert pool.perform(ClickButton(button=1)) == X11Performed()
    assert pool.perform(MovePointer(x=4, y=5)) == X11Performed()

    assert opener.calls == 1
    assert connection.commands == [ClickButton(button=1), MovePointer(x=4, y=5)]
    assert isinstance(pool.state, Ready)


def test_pool_connect_failure_degrades_and_does_not_retry():
    opener = Opener(X11ConnectionError("no DISPLAY"))
    pool = X11ConnectionPool(opener)

    attempt = pool.perform(ClickButton(button=1))

    assert isinstance(attempt, X11Unavailable)
    assert "no DISPLAY" in attempt.reason
    assert isinstance(pool.state, Dead)

    # Dead is terminal: later commands fall back immediately without hammering
    # a broken X server on every step.
    assert isinstance(pool.perform(ClickButton(button=1)), X11Unavailable)
    assert opener.calls == 1


def test_pool_reset_allows_a_new_connection():
    first = FakeConnection()
    second = FakeConnection()
    opener = Opener(X11ConnectionError("gone"), second)
    pool = X11ConnectionPool(opener)

    pool.perform(ClickButton(button=1))
    assert isinstance(pool.state, Dead)
    pool.reset()
    assert pool.state == Disconnected()

    assert pool.perform(ClickButton(button=1)) == X11Performed()
    assert opener.calls == 2
    assert second.commands == [ClickButton(button=1)]


def test_connection_loss_mid_command_marks_dead_and_reports_unavailable():
    connection = FakeConnection(X11ConnectionError("broken pipe"))
    pool = X11ConnectionPool(Opener(connection))

    attempt = pool.perform(ActivateWindow(window="Chrome"))

    assert isinstance(attempt, X11Unavailable)
    assert "broken pipe" in attempt.reason
    assert isinstance(pool.state, Dead)


def test_unsupported_command_keeps_the_pool_ready():
    connection = FakeConnection(X11UnsupportedError("ASCII only"))
    pool = X11ConnectionPool(Opener(connection))

    attempt = pool.perform(TypeText(text="héllo"))
    assert isinstance(attempt, X11Unavailable)
    assert "ASCII only" in attempt.reason
    assert isinstance(pool.state, Ready)


def test_unexpected_adapter_failure_degrades_instead_of_escaping():
    connection = FakeConnection(RuntimeError("adapter bug"))
    pool = X11ConnectionPool(Opener(connection))

    attempt = pool.perform(ClickButton(button=1))

    assert isinstance(attempt, X11Unavailable)
    assert isinstance(pool.state, Dead)


def test_assertion_from_adapter_is_a_logic_bug_and_propagates():
    connection = FakeConnection(AssertionError("unhandled variant"))
    pool = X11ConnectionPool(Opener(connection))

    with pytest.raises(AssertionError):
        pool.perform(ClickButton(button=1))

    # A logic bug must not masquerade as a dead transport and silently retry
    # forever through the spawn fallback.
    assert isinstance(pool.state, Ready)


def test_assertion_from_the_opener_is_a_logic_bug_and_propagates():
    """An AssertionError from the opener is exactly as much a logic bug as one
    from an adapter command: it used to be swallowed by `_acquire`'s
    transport-failure catch and retired the native path silently (L-6)."""

    opener = Opener(AssertionError("opener internal error"))
    pool = X11ConnectionPool(opener)

    with pytest.raises(AssertionError):
        pool.perform(ClickButton(button=1))

    # Nothing failed at the transport level, so the FSM must not report Dead —
    # the bug is loud and the pool is simply mid-connect.
    assert isinstance(pool.state, Connecting)
    assert opener.calls == 1


def test_close_closes_the_live_connection_and_returns_to_disconnected():
    connection = FakeConnection()
    pool = X11ConnectionPool(Opener(connection))
    pool.perform(ClickButton(button=1))

    pool.close()

    assert connection.closed is True
    assert pool.state == Disconnected()


def test_close_failure_is_reported_not_raised():
    class BadClose(FakeConnection):
        def close(self) -> None:
            raise OSError("cannot close")

    notes: list[str] = []
    pool = X11ConnectionPool(Opener(BadClose()), log=notes.append)
    pool.perform(ClickButton(button=1))

    pool.close()

    assert pool.state == Disconnected()
    assert any("cannot close" in note for note in notes)


def test_reset_from_ready_is_a_programmer_error():
    pool = X11ConnectionPool(Opener(FakeConnection()))
    pool.perform(ClickButton(button=1))
    with pytest.raises(AssertionError):
        pool.reset()


def test_pool_rejects_a_non_callable_opener():
    with pytest.raises(ValueError):
        X11ConnectionPool("not callable")


# --------------------------------------------------------------------------
# LinuxController integration: native path, fallback, validation
# --------------------------------------------------------------------------


def _controller(sink, runner=None) -> tuple[LinuxController, FakeRunner]:
    runner = runner or FakeRunner()
    return LinuxController(runner=runner, x11=sink), runner


def test_xdotool_key_uses_the_native_sink_without_spawning():
    sink = Sink(X11Performed())
    controller, runner = _controller(sink)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "ctrl+s"}))

    assert result.ok
    assert sink.commands == [KeyPress(keys="ctrl+s")]
    assert runner.calls == []


def test_wmctrl_actions_map_to_native_commands():
    sink = Sink(X11Performed())
    controller, runner = _controller(sink)

    controller.execute(Step("wmctrl", {"action": "activate", "window": "Chrome"}))
    controller.execute(Step("wmctrl", {"action": "close", "window": "Chrome"}))
    controller.execute(Step("wmctrl", {"action": "minimize", "window": "Chrome"}))
    controller.execute(Step("wmctrl", {"action": "maximize", "window": "Chrome"}))
    controller.execute(
        Step("wmctrl", {"action": "move", "window": "Chrome", "x": 5, "y": 6})
    )
    controller.execute(
        Step(
            "wmctrl",
            {"action": "resize", "window": "Chrome", "width": 800, "height": 600},
        )
    )

    assert sink.commands == [
        ActivateWindow(window="Chrome"),
        CloseWindow(window="Chrome"),
        MinimizeWindow(window="Chrome"),
        MaximizeWindow(window="Chrome"),
        MoveWindow(window="Chrome", x=5, y=6),
        ResizeWindow(window="Chrome", width=800, height=600),
    ]
    assert runner.calls == []


def test_xdotool_remaining_actions_map_to_native_commands():
    sink = Sink(X11Performed())
    controller, runner = _controller(sink)

    controller.execute(Step("xdotool", {"action": "type", "text": "hello"}))
    controller.execute(Step("xdotool", {"action": "mousemove", "x": 1, "y": 2}))
    controller.execute(Step("xdotool", {"action": "click", "button": 3}))
    controller.execute(
        Step("xdotool", {"action": "windowactivate", "window": "Chrome"})
    )

    assert sink.commands == [
        TypeText(text="hello"),
        MovePointer(x=1, y=2),
        ClickButton(button=3),
        ActivateWindow(window="Chrome"),
    ]
    assert runner.calls == []


def test_gui_click_uses_the_native_sink_without_spawning():
    class Resolver:
        def resolve(self, target, window_hint=None):
            from thera.contracts import GroundingResult

            return GroundingResult(found=True, x=10, y=20)

    sink = Sink(X11Performed())
    runner = FakeRunner()
    controller = LinuxController(runner=runner, resolver=Resolver(), x11=sink)

    result = controller.execute(Step("gui_click", {"target": "Save"}))

    assert result.ok
    assert sink.commands == [ClickAt(x=10, y=20, button=1)]
    assert runner.calls == []


def test_unavailable_pool_falls_back_to_the_exact_spawn_argv():
    sink = Sink(X11Unavailable(reason="pool dead"))
    controller, runner = _controller(sink)

    result = controller.execute(Step("wmctrl", {"action": "close", "window": "Chrome"}))

    assert result.ok
    assert runner.calls == [["wmctrl", "-c", "Chrome"]]


def test_broken_sink_still_falls_back_to_spawn():
    sink = Sink(RuntimeError("sink exploded"))
    controller, runner = _controller(sink)

    result = controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))

    assert result.ok
    assert runner.calls == [["xdotool", "key", "Return"]]


def test_sink_assertion_is_not_disguised_as_a_transport_failure():
    sink = Sink(AssertionError("unhandled variant"))
    controller, runner = _controller(sink)

    with pytest.raises(AssertionError):
        controller.execute(Step("xdotool", {"action": "key", "key": "Return"}))
    assert runner.calls == []


def test_bad_args_never_reach_the_native_sink_or_a_process():
    sink = Sink(X11Performed())
    controller, runner = _controller(sink)

    result = controller.execute(Step("xdotool", {"action": "mousemove", "x": "1", "y": 2}))

    assert result.reason == "bad_args"
    assert sink.commands == []
    assert runner.calls == []


def test_no_sink_keeps_the_existing_spawn_behaviour():
    runner = FakeRunner()
    controller = LinuxController(runner=runner)

    result = controller.execute(Step("xdotool", {"action": "click"}))

    assert result.ok
    assert runner.calls == [["xdotool", "click", "1"]]
