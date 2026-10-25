"""`python-xlib` adapter: command -> protocol request construction.

Hermetic by construction: a fake `python-xlib` namespace and an in-process
display record every request. No socket, no X server, no `python-xlib` install
is needed. Live EWMH/XTEST behaviour remains unverified until a desktop
session (see the module docstring).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from thera.execution.x11 import (
    ActivateWindow,
    ClickAt,
    ClickButton,
    CloseWindow,
    KeyPress,
    MaximizeWindow,
    MinimizeWindow,
    MovePointer,
    MoveWindow,
    ResizeWindow,
    TypeText,
    X11ConnectionError,
    X11UnsupportedError,
)
from thera.execution.x11_xlib import XlibConnection, build_default_x11_pool

# --------------------------------------------------------------------------
# Fake python-xlib surface
# --------------------------------------------------------------------------


class FakeClientMessage:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs


class FakeX:
    CurrentTime = 0
    AnyPropertyType = 0
    SubstructureRedirectMask = 1 << 20
    SubstructureNotifyMask = 1 << 19
    KeyPress = 2
    KeyRelease = 3
    ButtonPress = 4
    ButtonRelease = 5
    MotionNotify = 6


_KEY_SYMS = {
    "Return": 0xFF0D,
    "Tab": 0xFF09,
    "space": 0x20,
    "Control_L": 0xFFE3,
    "Shift_L": 0xFFE1,
    "Alt_L": 0xFFE9,
}


class FakeXK:
    @staticmethod
    def string_to_keysym(name: str) -> int:
        if name in _KEY_SYMS:
            return _KEY_SYMS[name]
        if len(name) == 1:
            return ord(name)
        return 0


class FakeProperty:
    def __init__(self, value) -> None:
        self.value = value


class FakeWindow:
    # Deliberately no `send_event` / `configure`: EWMH client messages are
    # addressed to the root window, so a regression back to the client window
    # fails loudly (AttributeError) instead of being silently accepted.
    def __init__(self, display: "FakeDisplay", window_id: int, title: str = "") -> None:
        self.display = display
        self.window_id = window_id
        self.title = title

    def get_full_property(self, atom, kind):
        if atom == self.display.atom("_NET_WM_NAME"):
            return FakeProperty(self.title.encode())
        return None


class FakeRoot:
    def __init__(self, display: "FakeDisplay") -> None:
        self.display = display
        self.events: list[tuple[FakeClientMessage, int]] = []

    def get_full_property(self, atom, kind):
        if atom == self.display.atom("_NET_CLIENT_LIST"):
            return FakeProperty(list(self.display.windows))
        return None

    def send_event(self, event, event_mask):
        self.events.append((event, event_mask))


class FakeDisplay:
    def __init__(self, windows: list[FakeWindow] | None = None) -> None:
        self.windows: dict[int, FakeWindow] = {
            window.window_id: window for window in (windows or [])
        }
        self.atoms: dict[str, int] = {}
        self.inputs: list[tuple[int, int, int, int]] = []
        self.synced = 0
        self.closed = False
        self.root = FakeRoot(self)

    def atom(self, name: str) -> int:
        return self.atoms.setdefault(name, len(self.atoms) + 1)

    def intern_atom(self, name: str) -> int:
        return self.atom(name)

    def screen(self):
        return SimpleNamespace(root=self.root)

    def create_resource_object(self, kind, window_id):
        assert kind == "window"
        return self.windows[int(window_id)]

    def keysym_to_keycode(self, keysym):
        return keysym & 0xFF

    def sync(self) -> None:
        self.synced += 1

    def xtest_fake_input(self, event_type, detail=0, time=0, root=0, x=0, y=0):
        self.inputs.append((event_type, detail, x, y))

    def close(self) -> None:
        self.closed = True


def _namespace(display: FakeDisplay):
    return SimpleNamespace(
        display=SimpleNamespace(Display=lambda: display),
        X=FakeX,
        XK=FakeXK,
        Xatom=SimpleNamespace(WM_NAME=99),
        protocol=SimpleNamespace(event=SimpleNamespace(ClientMessage=FakeClientMessage)),
    )


def _connection(*windows: FakeWindow) -> tuple[XlibConnection, FakeDisplay]:
    display = FakeDisplay(list(windows))
    return XlibConnection(xlib=_namespace(display), display=display), display


def _window(display: FakeDisplay, window_id: int, title: str = "") -> FakeWindow:
    window = FakeWindow(display, window_id, title)
    display.windows[window_id] = window
    return window


def _message(display: FakeDisplay) -> FakeClientMessage:
    assert len(display.root.events) == 1
    return display.root.events[0][0]


# --------------------------------------------------------------------------
# Window management
# --------------------------------------------------------------------------


def test_activate_by_id_sends_net_active_window_to_root():
    connection, display = _connection()
    window = _window(display, 0x03A0000A)

    connection.perform(ActivateWindow(window="0x03a0000a"))

    message = _message(display)
    assert message.kwargs["window"] is window
    assert message.kwargs["client_type"] == display.atom("_NET_ACTIVE_WINDOW")
    assert message.kwargs["data"] == (32, [1, 0, 0, 0, 0])
    assert display.root.events[0][1] == (
        FakeX.SubstructureRedirectMask | FakeX.SubstructureNotifyMask
    )
    assert display.synced == 1


def test_activate_by_title_is_case_insensitive_and_last_match_wins():
    connection, display = _connection()
    _window(display, 1, "Chrome — First")
    second = _window(display, 2, "chrome — Second")

    connection.perform(ActivateWindow(window="CHROME"))

    assert len(display.root.events) == 1
    message = _message(display)
    assert message.kwargs["window"] is second
    assert message.kwargs["client_type"] == display.atom("_NET_ACTIVE_WINDOW")


def test_unknown_title_is_unsupported_not_a_connection_failure():
    connection, _display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(ActivateWindow(window="No Such Window"))


def test_invalid_window_reference_is_unsupported():
    connection, _display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(CloseWindow(window="-1"))


def test_close_sends_net_close_window():
    connection, display = _connection()
    window = _window(display, 5)

    connection.perform(CloseWindow(window="5"))

    message = _message(display)
    assert message.kwargs["window"] is window
    assert message.kwargs["client_type"] == display.atom("_NET_CLOSE_WINDOW")
    assert message.kwargs["data"] == (32, [0, 1, 0, 0, 0])


def test_minimize_sends_hidden_state():
    connection, display = _connection()
    window = _window(display, 5)

    connection.perform(MinimizeWindow(window="5"))

    message = _message(display)
    assert message.kwargs["window"] is window
    assert message.kwargs["client_type"] == display.atom("_NET_WM_STATE")
    assert message.kwargs["data"] == (
        32,
        [1, display.atom("_NET_WM_STATE_HIDDEN"), 0, 1, 0],
    )


def test_maximize_sends_both_maximized_states():
    connection, display = _connection()
    window = _window(display, 5)

    connection.perform(MaximizeWindow(window="5"))

    message = _message(display)
    assert message.kwargs["window"] is window
    data = message.kwargs["data"]
    assert data == (
        32,
        [
            1,
            display.atom("_NET_WM_STATE_MAXIMIZED_VERT"),
            display.atom("_NET_WM_STATE_MAXIMIZED_HORZ"),
            1,
            0,
        ],
    )


def test_move_and_resize_use_net_moveresize_window():
    connection, display = _connection()
    window = _window(display, 5)

    connection.perform(MoveWindow(window="5", x=30, y=40))
    connection.perform(ResizeWindow(window="5", width=800, height=600))

    move, resize = [event for event, _mask in display.root.events]
    assert move.kwargs["window"] is window
    assert move.kwargs["client_type"] == display.atom("_NET_MOVERESIZE_WINDOW")
    # Source indication (application) | X | Y flags.
    assert move.kwargs["data"] == (32, [0x1300, 30, 40, 0, 0])

    assert resize.kwargs["window"] is window
    assert resize.kwargs["client_type"] == display.atom("_NET_MOVERESIZE_WINDOW")
    # Source indication (application) | width | height flags.
    assert resize.kwargs["data"] == (32, [0x1C00, 0, 0, 800, 600])
    assert display.synced == 2


# --------------------------------------------------------------------------
# Pointer / keyboard (XTEST)
# --------------------------------------------------------------------------


def test_mousemove_and_click_are_xtest_events():
    connection, display = _connection()

    connection.perform(MovePointer(x=10, y=20))
    connection.perform(ClickButton(button=3))

    assert display.inputs == [
        (FakeX.MotionNotify, 0, 10, 20),
        (FakeX.ButtonPress, 3, 0, 0),
        (FakeX.ButtonRelease, 3, 0, 0),
    ]


def test_click_at_moves_then_clicks():
    connection, display = _connection()

    connection.perform(ClickAt(x=7, y=8))

    assert display.inputs == [
        (FakeX.MotionNotify, 0, 7, 8),
        (FakeX.ButtonPress, 1, 0, 0),
        (FakeX.ButtonRelease, 1, 0, 0),
    ]


def test_key_combo_presses_modifiers_then_key_and_releases_in_reverse():
    connection, display = _connection()

    connection.perform(KeyPress(keys="ctrl+s"))

    control = FakeXK.string_to_keysym("Control_L") & 0xFF
    s_key = ord("s")
    assert display.inputs == [
        (FakeX.KeyPress, control, 0, 0),
        (FakeX.KeyPress, s_key, 0, 0),
        (FakeX.KeyRelease, s_key, 0, 0),
        (FakeX.KeyRelease, control, 0, 0),
    ]


def test_type_text_shifts_uppercase_and_handles_named_keys():
    connection, display = _connection()

    connection.perform(TypeText(text="Hi\n"))

    shift = FakeXK.string_to_keysym("Shift_L") & 0xFF
    h = ord("h")
    i = ord("i")
    enter = FakeXK.string_to_keysym("Return") & 0xFF
    assert display.inputs == [
        (FakeX.KeyPress, shift, 0, 0),
        (FakeX.KeyPress, h, 0, 0),
        (FakeX.KeyRelease, h, 0, 0),
        (FakeX.KeyRelease, shift, 0, 0),
        (FakeX.KeyPress, i, 0, 0),
        (FakeX.KeyRelease, i, 0, 0),
        (FakeX.KeyPress, enter, 0, 0),
        (FakeX.KeyRelease, enter, 0, 0),
    ]


def test_non_ascii_text_is_declined_before_any_input():
    connection, display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(TypeText(text="héllo"))


def test_key_with_an_empty_plus_segment_is_declared_unsupported():
    """L-3: `_key` filtered empty split segments, so "ctrl++" would tap only
    the ctrl modifier and swallow the '+'. An empty segment is corrupt input,
    not a keystroke: declare it unsupported instead of silently dropping it."""

    connection, display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(KeyPress(keys="ctrl++"))

    assert display.inputs == [], "no input may be produced from a corrupt key spec"

    assert display.inputs == []


def test_layout_dependent_punctuation_falls_back_instead_of_guessing():
    connection, display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(TypeText(text="a-b"))

    assert display.inputs == []


def test_missing_xtest_extension_is_unsupported_not_a_dead_connection():
    class NoXtestDisplay(FakeDisplay):
        xtest_fake_input = None

    display = NoXtestDisplay()
    connection = XlibConnection(
        xlib=_namespace(display), display=display
    )

    with pytest.raises(X11UnsupportedError):
        connection.perform(MovePointer(x=1, y=2))


def test_unknown_key_name_is_unsupported():
    connection, _display = _connection()

    with pytest.raises(X11UnsupportedError):
        connection.perform(KeyPress(keys="NotAKey"))


# --------------------------------------------------------------------------
# Construction / shutdown
# --------------------------------------------------------------------------


def test_missing_python_xlib_is_a_connection_error_not_an_import_crash():
    def missing() -> object:
        raise ImportError("no Xlib")

    with pytest.raises(X11ConnectionError):
        XlibConnection(importer=missing)


def test_display_open_failure_is_a_connection_error():
    class BrokenDisplay:
        @staticmethod
        def Display():
            raise OSError("no DISPLAY")

    with pytest.raises(X11ConnectionError):
        XlibConnection(
            xlib=SimpleNamespace(display=BrokenDisplay),
            importer=lambda: None,
        )


def test_close_closes_the_display_once():
    connection, display = _connection()

    connection.close()
    connection.close()

    assert display.closed is True


def test_default_pool_factory_does_no_io_at_construction():
    pool = build_default_x11_pool()
    assert pool.state.tag.value == "disconnected"
