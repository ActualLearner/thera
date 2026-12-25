"""Key chords as people write them ("ctrl+s", "volume up"), checked and named."""

from dataclasses import dataclass

from Xlib import XK

XK.load_keysym_group("xf86")

MODIFIERS = {
    "ctrl": "Control_L",
    "control": "Control_L",
    "alt": "Alt_L",
    "shift": "Shift_L",
    "super": "Super_L",
    "meta": "Super_L",
    "win": "Super_L",
}
MODIFIER_LABELS = {"Control_L": "Ctrl", "Alt_L": "Alt", "Shift_L": "Shift", "Super_L": "Super"}

#: Every key that has a name. Keys outside this list, such as "power off", cannot be pressed.
KEY_NAMES = {
    **{f"f{number}": f"F{number}" for number in range(1, 13)},
    "enter": "Return",
    "return": "Return",
    "esc": "Escape",
    "escape": "Escape",
    "space": "space",
    "tab": "Tab",
    "backspace": "BackSpace",
    "delete": "Delete",
    "del": "Delete",
    "insert": "Insert",
    "home": "Home",
    "end": "End",
    "pageup": "Page_Up",
    "pagedown": "Page_Down",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "print": "Print",
    "printscreen": "Print",
    "plus": "plus",
    "volumeup": "XF86AudioRaiseVolume",
    "volumedown": "XF86AudioLowerVolume",
    "mute": "XF86AudioMute",
    "play": "XF86AudioPlay",
    "pause": "XF86AudioPlay",
    "playpause": "XF86AudioPlay",
    "next": "XF86AudioNext",
    "previous": "XF86AudioPrev",
    "brightnessup": "XF86MonBrightnessUp",
    "brightnessdown": "XF86MonBrightnessDown",
}
KEY_LABELS = {
    **MODIFIER_LABELS,
    "Return": "Enter",
    "KP_Enter": "Enter",
    "space": "Space",
    "Page_Up": "Page Up",
    "Page_Down": "Page Down",
    "XF86AudioRaiseVolume": "Volume up",
    "XF86AudioLowerVolume": "Volume down",
    "XF86AudioMute": "Mute",
    "XF86AudioPlay": "Play/pause",
    "XF86AudioNext": "Next track",
    "XF86AudioPrev": "Previous track",
    "XF86MonBrightnessUp": "Brightness up",
    "XF86MonBrightnessDown": "Brightness down",
}


@dataclass(frozen=True)
class Chord:
    """A key with its modifiers, by X keysym name."""

    key: str
    modifiers: frozenset[str] = frozenset()

    @property
    def label(self) -> str:
        held = [MODIFIER_LABELS[m] for m in MODIFIER_LABELS if m in self.modifiers]
        key = KEY_LABELS.get(self.key, self.key.upper() if len(self.key) == 1 else self.key)
        return "+".join([*held, key])

    @property
    def is_global(self) -> bool:
        """The desktop answers it, not a window: media keys and window-manager shortcuts."""
        return (
            self.key.startswith("XF86")
            or self.key in {"Print", "Super_L"}
            or "Super_L" in self.modifiers
            or {"Control_L", "Alt_L"} <= self.modifiers
        )


def parse_chord(text: str) -> Chord | None:
    """Read "Ctrl+Shift+T", "volume up" or "F5"; None when some part is not a known key."""
    parts = [part.strip() for part in text.strip().replace("++", "+plus").split("+")]
    *held, last = parts
    modifiers = [MODIFIERS.get(part.casefold()) for part in held]
    if None in modifiers:
        return None
    if last.casefold() in MODIFIERS and not held:
        return Chord(MODIFIERS[last.casefold()])
    key = KEY_NAMES.get(last.casefold().replace(" ", "").replace("_", ""))
    if key is None and len(last) == 1 and last.isprintable():
        key = last.lower()
    if key is None:
        return None
    return Chord(key, frozenset(m for m in modifiers if m))
