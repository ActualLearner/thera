"""Starting Thera when the user logs in, through an entry in ~/.config/autostart."""

import os
from collections.abc import Mapping
from pathlib import Path

from thera.errors import TheraError


class LoginEntry:
    def __init__(self, environment: Mapping[str, str] = os.environ) -> None:
        config = environment.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        self._file = Path(config) / "autostart" / "sh.thera.desktop"
        #: How the user started Thera; the window passes it on. Empty when run from source.
        self._launcher = environment.get("THERA_LAUNCHER", "")

    @property
    def is_on(self) -> bool:
        return self._file.exists()

    def set(self, on: bool) -> None:
        if not on:
            self._file.unlink(missing_ok=True)
            return
        if not self._launcher:
            raise TheraError("Only an installed Thera can start when you log in.")
        path = self._launcher
        for special in '\\"`$':
            path = path.replace(special, f"\\{special}")
        self._file.parent.mkdir(parents=True, exist_ok=True)
        self._file.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Thera\n"
            f'Exec="{path.replace("%", "%%")}" --hidden\n'
            "X-GNOME-Autostart-enabled=true\n"
        )
