"""`python-xlib` adapter for the pooled X11 client (ticket 16).

This is the real side of :mod:`thera.execution.x11`. The pool owns lifecycle
and fallback; this module only turns a typed command into X11 requests over
one already-open display:

* window management uses EWMH client messages (`_NET_ACTIVE_WINDOW`,
  `_NET_CLOSE_WINDOW`, `_NET_WM_STATE`, `_NET_MOVERESIZE_WINDOW`) sent to the
  root window,
* pointer and keyboard input use the XTEST extension,
* a window argument is either an X id (``0x…`` or decimal) or a title matched
  case-insensitively against `_NET_CLIENT_LIST` (last match wins, mirroring
  `WmctrlClient.find_window`).

Everything is lazy and injectable: importing this module never imports
`python-xlib`, and the adapter accepts an already-open `display` plus the
`xlib` namespace for hermetic tests. The dependency is declared in
`pyproject.toml`; if it is missing at runtime, construction raises
`X11ConnectionError`, which the pool records as ``Dead`` and the controller
falls back to spawning `wmctrl`/`xdotool` (A3).

Live verification is **pending a desktop session**: this repo's test box has no
X display, so the EWMH/XTEST calls below are code-path-only. Only the
command-construction logic is pinned by tests against a fake namespace.

Latency (ticket 16): pooled dispatch targets ``~1 ms`` versus ``~30 ms`` for a
fresh spawn. Both are **design targets, not measurements**.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Callable, assert_never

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
    X11CommandRequest,
    X11ConnectionError,
    X11UnsupportedError,
)

#: xdotool-style modifier names -> X keysym names.
_MODIFIER_KEYSYMS = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "alt": "Alt_L",
    "shift": "Shift_L",
    "super": "Super_L",
    "meta": "Meta_L",
}

#: Printable characters the native text path types without Shift. Uppercase
#: letters use Shift on the same key. Punctuation is deliberately declined: the
#: shifted/unshifted mapping depends on the user's keyboard layout, so the
#: spawn path (xdotool, layout-aware) handles it instead.
_UNSHIFTED = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")


def _import_xlib() -> Any:
    """Import the `python-xlib` pieces this adapter uses.

    Raises:
        X11ConnectionError: the package is not installed. The pool treats this
            as a dead connection and the controller spawns the tool instead.
    """
    try:
        from Xlib import X, XK, Xatom, display
        from Xlib.protocol import event
    except ImportError as exc:
        raise X11ConnectionError(
            "the pooled X11 client needs the `python-xlib` package; "
            "install it with `pip install python-xlib`"
        ) from exc
    return SimpleNamespace(
        display=display,
        X=X,
        XK=XK,
        Xatom=Xatom,
        protocol=SimpleNamespace(event=event),
    )


class XlibConnection:
    """One long-lived `python-xlib` display, addressed by typed commands.

    Args:
        xlib: an injected `python-xlib`-shaped namespace (tests). When omitted,
            `python-xlib` is imported lazily.
        display: an already-open display object. When omitted, a display is
            opened through `xlib.display.Display()`.
        importer: test seam for the lazy import; defaults to `_import_xlib`.
    """

    def __init__(
        self,
        *,
        xlib: Any | None = None,
        display: Any | None = None,
        importer: Callable[[], Any] | None = None,
    ) -> None:
        if xlib is None:
            try:
                xlib = (importer or _import_xlib)()
            except X11ConnectionError:
                raise
            except ImportError as exc:
                raise X11ConnectionError(
                    "the pooled X11 client needs the `python-xlib` package; "
                    "install it with `pip install python-xlib`"
                ) from exc
        self._xlib = xlib
        if display is None:
            try:
                display = xlib.display.Display()
            except Exception as exc:
                raise X11ConnectionError(
                    f"could not open an X11 display: {exc}"
                ) from exc
        self._display = display
        self._atoms: dict[str, int] = {}
        self._closed = False

    # -- public API --------------------------------------------------------

    def perform(self, command: X11CommandRequest) -> None:
        match command:
            case KeyPress(keys=keys):
                self._key(keys)
            case TypeText(text=text):
                self._type_text(text)
            case MovePointer(x=x, y=y):
                self._move_pointer(x, y)
            case ClickButton(button=button):
                self._click(button)
            case ClickAt(x=x, y=y, button=button):
                self._move_pointer(x, y)
                self._click(button)
            case ActivateWindow(window=window):
                self._activate(window)
            case CloseWindow(window=window):
                self._close_window(window)
            case MinimizeWindow(window=window):
                self._set_state(window, add=True, atoms=("_NET_WM_STATE_HIDDEN",))
            case MaximizeWindow(window=window):
                self._set_state(
                    window,
                    add=True,
                    atoms=(
                        "_NET_WM_STATE_MAXIMIZED_VERT",
                        "_NET_WM_STATE_MAXIMIZED_HORZ",
                    ),
                )
            case MoveWindow(window=window, x=x, y=y):
                self._move_window(window, x, y)
            case ResizeWindow(window=window, width=width, height=height):
                self._resize_window(window, width, height)
            case _ as unreachable:
                assert_never(unreachable)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._display.close()

    # -- window plumbing ---------------------------------------------------

    def _atom(self, name: str) -> int:
        if name not in self._atoms:
            self._atoms[name] = int(self._display.intern_atom(name))
        return self._atoms[name]

    def _root(self) -> Any:
        return self._display.screen().root

    def _window(self, reference: str) -> Any:
        """Resolve an X id or a window title to a window resource."""
        try:
            window_id = int(reference, 0)
        except (TypeError, ValueError):
            window_id = self._find_by_title(reference)
        if window_id <= 0:
            raise X11UnsupportedError(f"not an X11 window reference: {reference!r}")
        return self._display.create_resource_object("window", window_id)

    def _find_by_title(self, title: str) -> int:
        needle = title.lower()
        prop = self._root().get_full_property(
            self._atom("_NET_CLIENT_LIST"), self._xlib.X.AnyPropertyType
        )
        if prop is None:
            raise X11UnsupportedError("the window manager exposes no _NET_CLIENT_LIST")
        match: int | None = None
        for window_id in prop.value:
            window = self._display.create_resource_object("window", int(window_id))
            name = self._window_name(window)
            if name is not None and needle in name.lower():
                match = int(window_id)  # last match, mirroring WmctrlClient's tie-break
        if match is None:
            raise X11UnsupportedError(f"no X11 window titled {title!r}")
        return match

    def _window_name(self, window: Any) -> str | None:
        for atom, kind in (
            ("_NET_WM_NAME", self._atom("UTF8_STRING")),
            ("WM_NAME", self._xlib.X.AnyPropertyType),
        ):
            prop = window.get_full_property(self._atom(atom), kind)
            if prop is None:
                continue
            value = prop.value
            if isinstance(value, bytes):
                return value.decode("utf-8", errors="replace")
            if isinstance(value, str):
                return value
        return None

    def _send_client_message(
        self, window: Any, message_type: str, data: list[int]
    ) -> None:
        # EWMH client messages are addressed *to the root window*; the target
        # window is the event's `window` field (and, for _NET_WM_STATE, the
        # subject of the state change). Sending to the client window instead is
        # silently ignored by most window managers.
        event = self._xlib.protocol.event.ClientMessage(
            window=window,
            client_type=self._atom(message_type),
            data=(32, data),
        )
        self._root().send_event(
            event,
            event_mask=(
                self._xlib.X.SubstructureRedirectMask
                | self._xlib.X.SubstructureNotifyMask
            ),
        )
        self._sync()

    def _activate(self, reference: str) -> None:
        window = self._window(reference)
        self._send_client_message(
            window,
            "_NET_ACTIVE_WINDOW",
            [1, int(self._xlib.X.CurrentTime), 0, 0, 0],
        )

    def _close_window(self, reference: str) -> None:
        window = self._window(reference)
        self._send_client_message(
            window,
            "_NET_CLOSE_WINDOW",
            [int(self._xlib.X.CurrentTime), 1, 0, 0, 0],
        )

    def _set_state(self, reference: str, *, add: bool, atoms: tuple[str, ...]) -> None:
        window = self._window(reference)
        first = self._atom(atoms[0])
        second = self._atom(atoms[1]) if len(atoms) > 1 else 0
        self._send_client_message(
            window,
            "_NET_WM_STATE",
            [1 if add else 0, first, second, 1, 0],
        )

    #: _NET_MOVERESIZE_WINDOW flag bits and application source indication.
    _MOVERESIZE_X = 0x0100
    _MOVERESIZE_Y = 0x0200
    _MOVERESIZE_W = 0x0400
    _MOVERESIZE_H = 0x0800
    _SOURCE_APPLICATION = 0x1000

    def _move_window(self, reference: str, x: int, y: int) -> None:
        window = self._window(reference)
        flags = (
            self._SOURCE_APPLICATION | self._MOVERESIZE_X | self._MOVERESIZE_Y
        )
        self._send_client_message(window, "_NET_MOVERESIZE_WINDOW", [flags, x, y, 0, 0])

    def _resize_window(self, reference: str, width: int, height: int) -> None:
        window = self._window(reference)
        flags = (
            self._SOURCE_APPLICATION | self._MOVERESIZE_W | self._MOVERESIZE_H
        )
        self._send_client_message(
            window, "_NET_MOVERESIZE_WINDOW", [flags, 0, 0, width, height]
        )

    # -- input -------------------------------------------------------------

    def _sync(self) -> None:
        self._display.sync()

    def _fake_input(self, event_type: int, **kwargs: Any) -> None:
        # `python-xlib` registers XTEST as an extension method on the display
        # when the extension initialises (`display.xtest_fake_input`); calling
        # `Xlib.ext.xtest.fake_input` directly passes the wrong `self`.
        fake_input = getattr(self._display, "xtest_fake_input", None)
        if fake_input is None:
            raise X11UnsupportedError("this X server does not expose the XTEST extension")
        fake_input(event_type, **kwargs)

    def _keycode(self, keysym_name: str) -> int:
        keysym = self._xlib.XK.string_to_keysym(keysym_name)
        if not keysym and len(keysym_name) == 1:
            keysym = ord(keysym_name)
        if not keysym:
            raise X11UnsupportedError(f"unknown key name {keysym_name!r}")
        keycode = self._display.keysym_to_keycode(keysym)
        if not keycode:
            raise X11UnsupportedError(f"no keycode for {keysym_name!r}")
        return int(keycode)

    def _key(self, keys: str) -> None:
        """Tap ``keys`` (e.g. "ctrl+s"); an empty '+' segment is corrupt input
        and is declared unsupported, never silently dropped (L-3): dropping
        would turn "ctrl++" into tapping the ctrl modifier alone."""
        parts = keys.split("+")
        if any(part == "" for part in parts):
            raise X11UnsupportedError(
                f"corrupt key specification {keys!r}: empty '+' segment"
            )
        names = [_MODIFIER_KEYSYMS.get(part.lower(), part) for part in parts]
        keycodes = [self._keycode(name) for name in names]
        self._tap_keycodes(keycodes)

    def _tap_keycodes(self, keycodes: list[int]) -> None:
        for keycode in keycodes:
            self._fake_input(self._xlib.X.KeyPress, detail=keycode)
        for keycode in reversed(keycodes):
            self._fake_input(self._xlib.X.KeyRelease, detail=keycode)
        self._sync()

    def _type_text(self, text: str) -> None:
        # Validate the whole string first: a partial native type followed by a
        # fallback spawn would duplicate the prefix. Either the adapter types
        # all of it or the pool spawns xdotool for all of it.
        for char in text:
            if char in ("\n", "\t", " "):
                continue
            if char in _UNSHIFTED:
                continue
            if char.isupper() and char.lower() in _UNSHIFTED:
                continue
            raise X11UnsupportedError(
                f"native text input cannot type {char!r} on an unknown layout"
            )

        shift = self._keycode("Shift_L")
        for char in text:
            if char == "\n":
                self._tap_keycodes([self._keycode("Return")])
            elif char == "\t":
                self._tap_keycodes([self._keycode("Tab")])
            elif char == " ":
                self._tap_keycodes([self._keycode("space")])
            elif char in _UNSHIFTED:
                self._tap_keycodes([self._keycode(char)])
            else:
                self._tap_keycodes([shift, self._keycode(char.lower())])

    def _move_pointer(self, x: int, y: int) -> None:
        self._fake_input(self._xlib.X.MotionNotify, x=x, y=y)
        self._sync()

    def _click(self, button: int) -> None:
        self._fake_input(self._xlib.X.ButtonPress, detail=button)
        self._fake_input(self._xlib.X.ButtonRelease, detail=button)
        self._sync()


def build_default_x11_pool(
    *,
    clock: Callable[[], float] | None = None,
    log: Callable[[str], None] | None = None,
):
    """A pool over a real `python-xlib` display, opened on first use.

    Importing or constructing this factory does no I/O; the desktop
    composition root injects the result into `LinuxController(x11=...)`.
    """
    from thera.execution.x11 import X11ConnectionPool

    kwargs: dict[str, Any] = {}
    if clock is not None:
        kwargs["clock"] = clock
    if log is not None:
        kwargs["log"] = log
    return X11ConnectionPool(lambda: XlibConnection(), **kwargs)


__all__ = ["XlibConnection", "build_default_x11_pool"]
