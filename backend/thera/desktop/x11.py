"""Windows and keys on an X11 desktop, over one connection to the X server.

Window changes go through the window manager (EWMH and ICCCM messages), input through the
XTEST extension. Both are requests: a method here returns once the change can be seen, and
raises `StepFailed` when it does not come.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from Xlib import XK, X, display, error
from Xlib.ext import xinerama, xtest
from Xlib.protocol import event

from thera.desktop.apps import TERMINAL_CLASSES
from thera.desktop.keyboard import Chord
from thera.desktop.model import Window
from thera.errors import StepFailed

OWN_CLASS = "thera"
#: Source indication: a pager, which window managers let take focus.
_PAGER = 2
_HIDDEN_TYPES = ("_NET_WM_WINDOW_TYPE_DESKTOP", "_NET_WM_WINDOW_TYPE_DOCK")


@dataclass(frozen=True)
class Area:
    x: int
    y: int
    width: int
    height: int

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height

    def clip(self, other: "Area") -> "Area":
        left, top = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        return Area(left, top, right - left, bottom - top)


class X11:
    """A connection to the X server of the user's session."""

    def __init__(self, name: str) -> None:
        self._display = display.Display(name)
        # Windows vanish at any time; a request about a closed one is not worth a traceback.
        self._display.set_error_handler(lambda *_: None)
        self._root = self._display.screen().root
        #: Window classes that belong to terminals, lower case.
        self.terminal_classes = TERMINAL_CLASSES
        if not self._display.has_extension("XTEST"):
            raise StepFailed("This X server does not accept keys from programs (no XTEST).")

    def close(self) -> None:
        self._display.close()

    # -- looking ----------------------------------------------------------------------------

    def windows(self) -> list[Window]:
        """The user's open windows, topmost first, minimized ones last. Not Thera's own."""
        ids = self._ids(self._root, "_NET_CLIENT_LIST_STACKING")
        shown: list[Window] = []
        hidden: list[Window] = []
        for identifier in reversed(ids):
            window = self._describe(identifier)
            if window is None:
                continue
            if self._has_state(identifier, "_NET_WM_STATE_HIDDEN"):
                hidden.append(window)
            else:
                shown.append(window)
        return shown + hidden

    def active(self) -> int:
        """The id of the window with the focus, or 0."""
        return next(iter(self._ids(self._root, "_NET_ACTIVE_WINDOW")), 0)

    def _describe(self, identifier: int) -> Window | None:
        resource = self._resource(identifier)
        types = self._ids(resource, "_NET_WM_WINDOW_TYPE")
        if any(self._atom(name) in types for name in _HIDDEN_TYPES):
            return None
        if self._has_state(identifier, "_NET_WM_STATE_SKIP_TASKBAR"):
            return None
        try:
            names = resource.get_wm_class() or ("", "")
        except error.XError:
            return None
        if OWN_CLASS in {name.casefold() for name in names}:
            return None
        title = self._title(resource)
        if not title and not any(names):
            return None
        return Window(
            id=identifier,
            app=names[1] or names[0],
            title=title or names[1],
            is_terminal=any(name.casefold() in self.terminal_classes for name in names),
        )

    def _title(self, resource: Any) -> str:
        for name in ("_NET_WM_NAME", "WM_NAME"):
            value = self._property(resource, name)
            if value is not None:
                text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
                return "".join(c for c in text if c.isprintable()).strip()
        return ""

    # -- changing windows -------------------------------------------------------------------

    async def focus(self, window: Window) -> None:
        self._ask_manager(window.id, "_NET_ACTIVE_WINDOW", _PAGER, X.CurrentTime, 0)
        # A window that was just minimized counts as active for a moment longer. Taking that for
        # the answer would send the next keys to another window.
        await self._until(
            lambda: (
                self.active() == window.id
                and not self._has_state(window.id, "_NET_WM_STATE_HIDDEN")
            ),
            2,
            f"{window.title} did not come to the front.",
        )

    async def minimize(self, window: Window) -> None:
        self._ask_manager(window.id, "WM_CHANGE_STATE", 3)  # IconicState
        await self._until(
            lambda: self._has_state(window.id, "_NET_WM_STATE_HIDDEN"),
            2,
            f"{window.title} did not minimize.",
        )

    async def maximize(self, window: Window) -> None:
        self._set_maximized(window.id, True)
        await self._until(
            lambda: self._has_state(window.id, "_NET_WM_STATE_MAXIMIZED_VERT"),
            2,
            f"{window.title} did not maximize.",
        )

    async def place(self, window: Window, side: str) -> None:
        """Fill the left or right half of the screen the window is on."""
        self._set_maximized(window.id, False)
        await asyncio.sleep(0.1)
        area = self._screen_of(window.id)
        half = area.width // 2
        frame = self._ids(self._resource(window.id), "_NET_FRAME_EXTENTS") or [0, 0, 0, 0]
        left, right, top, bottom = frame[:4]
        x = area.x + (half if side == "right" else 0)
        moved = 0xF << 8 | _PAGER << 12 | X.NorthWestGravity
        self._ask_manager(
            window.id,
            "_NET_MOVERESIZE_WINDOW",
            moved,
            x,
            area.y,
            half - left - right,
            area.height - top - bottom,
        )
        await self._until(
            lambda: abs(self._frame(window.id).x - x - left) < 9,
            2,
            f"{window.title} did not move.",
        )

    async def close_window(self, window: Window) -> bool:
        """Ask the window to close. False when it stays, for example to offer saving."""
        self._ask_manager(window.id, "_NET_CLOSE_WINDOW", X.CurrentTime, _PAGER)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if window.id not in self._ids(self._root, "_NET_CLIENT_LIST"):
                return True
            await asyncio.sleep(0.05)
        return False

    def _set_maximized(self, identifier: int, on: bool) -> None:
        self._ask_manager(
            identifier,
            "_NET_WM_STATE",
            int(on),
            self._atom("_NET_WM_STATE_MAXIMIZED_VERT"),
            self._atom("_NET_WM_STATE_MAXIMIZED_HORZ"),
            _PAGER,
        )

    def _screen_of(self, identifier: int) -> Area:
        """The usable part of the monitor that shows the middle of the window."""
        frame = self._frame(identifier)
        x, y = frame.x + frame.width // 2, frame.y + frame.height // 2
        whole = self._display.screen()
        monitors = [Area(0, 0, whole.width_in_pixels, whole.height_in_pixels)]
        if self._display.has_extension("XINERAMA"):
            found = xinerama.query_screens(self._root).screens
            monitors = [Area(s.x, s.y, s.width, s.height) for s in found] or monitors
        monitor = next((area for area in monitors if area.contains(x, y)), monitors[0])
        work = self._ids(self._root, "_NET_WORKAREA")
        return monitor.clip(Area(*work[:4])) if len(work) >= 4 else monitor

    def _frame(self, identifier: int) -> Area:
        try:
            window = self._resource(identifier)
            size = window.get_geometry()
            corner = self._root.translate_coords(window, 0, 0)
        except error.XError:
            raise StepFailed("That window is gone.") from None
        return Area(corner.x, corner.y, size.width, size.height)

    # -- input ------------------------------------------------------------------------------

    async def press(self, chord: Chord) -> None:
        single = len(chord.key) == 1
        keysym = _keysym(chord.key) if single else XK.string_to_keysym(chord.key)
        held = [self._display.keysym_to_keycode(XK.string_to_keysym(m)) for m in chord.modifiers]
        async with _Scratch(self._display) as scratch:
            code, shifted = await scratch.key_for(keysym)
            if shifted:
                held.append(self._display.keysym_to_keycode(XK.XK_Shift_L))
            self._tap(code, held)

    async def type(self, text: str) -> None:
        shift = self._display.keysym_to_keycode(XK.XK_Shift_L)
        async with _Scratch(self._display) as scratch:
            for character in text:
                code, shifted = await scratch.key_for(_keysym(character))
                self._tap(code, [shift] if shifted else [])
                await asyncio.sleep(0.004)  # some toolkits drop keys that arrive all at once

    def _tap(self, code: int, held: list[int]) -> None:
        for key in [*held, code]:
            xtest.fake_input(self._display, X.KeyPress, key)
        for key in reversed([*held, code]):
            xtest.fake_input(self._display, X.KeyRelease, key)
        self._display.sync()

    # -- the protocol -----------------------------------------------------------------------

    async def _until(self, done: Callable[[], bool], seconds: float, failure: str) -> None:
        deadline = time.monotonic() + seconds
        while not done():
            if time.monotonic() > deadline:
                raise StepFailed(failure)
            await asyncio.sleep(0.03)

    def _ask_manager(self, identifier: int, message: str, *data: int) -> None:
        self._root.send_event(
            event.ClientMessage(
                window=self._resource(identifier),
                client_type=self._atom(message),
                data=(32, [*data, 0, 0, 0, 0, 0][:5]),
            ),
            event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask,
        )
        self._display.sync()

    def _atom(self, name: str) -> int:
        return int(self._display.intern_atom(name))

    def _resource(self, identifier: int) -> Any:
        return self._display.create_resource_object("window", identifier)

    def _property(self, resource: Any, name: str) -> Any:
        try:
            found = resource.get_full_property(self._atom(name), X.AnyPropertyType)
        except error.XError:
            return None
        return None if found is None else found.value

    def _ids(self, resource: Any, name: str) -> list[int]:
        value = self._property(resource, name)
        return [] if value is None or isinstance(value, bytes | str) else [int(v) for v in value]

    def _has_state(self, identifier: int, state: str) -> bool:
        return self._atom(state) in self._ids(self._resource(identifier), "_NET_WM_STATE")


def _keysym(character: str) -> int:
    if character == "\n":
        return int(XK.XK_Return)
    if character == "\t":
        return int(XK.XK_Tab)
    code = ord(character)
    # Latin-1 characters are their own keysym; all others have one in the Unicode range.
    return code if 0x20 <= code <= 0xFF else 0x01000000 | code


class _Scratch:
    """Finds the key for a character, borrowing an unused key when the layout has none.

    That makes typing independent of the keyboard layout: "é", "ሰ" and "~" all arrive on a
    plain US keyboard. The borrowed key is given back at the end.
    """

    def __init__(self, connection: Any) -> None:
        self._display = connection
        self._first = connection.display.info.min_keycode
        last = connection.display.info.max_keycode
        self._map = connection.get_keyboard_mapping(self._first, last - self._first + 1)
        self._width = len(self._map[0])
        # Bits 13 and 14 of the pointer state hold the layout the user has switched to.
        self._group = connection.screen().root.query_pointer().mask >> 13 & 3
        unused = [i for i, row in enumerate(self._map) if not any(row)]
        self._spare = self._first + unused[-1] if unused else None
        self._borrowed: int | None = None

    async def __aenter__(self) -> "_Scratch":
        return self

    async def __aexit__(self, *_: object) -> None:
        if self._borrowed is not None:
            await asyncio.sleep(0.05)  # let the last borrowed key be read before it changes
            self._remap(0)

    async def key_for(self, keysym: int) -> tuple[int, bool]:
        """The keycode for a keysym, and whether Shift has to be held."""
        offset = 2 * self._group if 2 * self._group + 1 < self._width else 0
        for shifted in (False, True):
            for index, row in enumerate(self._map):
                if row[offset + shifted] == keysym:
                    return self._first + index, shifted
        if self._spare is None:
            raise StepFailed("This keyboard layout leaves no free key to type that character.")
        if self._borrowed != keysym:
            await asyncio.sleep(0.03)
            self._remap(keysym)
            await asyncio.sleep(0.03)
        return self._spare, False

    def _remap(self, keysym: int) -> None:
        self._display.change_keyboard_mapping(self._spare, [[keysym] * self._width])
        self._display.sync()
        self._borrowed = keysym or None
