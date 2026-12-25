"""The environment for programs Thera starts: the user's own, without our packaging."""

import os
from collections.abc import Mapping


def clean_environment(environment: Mapping[str, str] = os.environ) -> dict[str, str]:
    """Undo what the packaged app added to its own environment.

    PyInstaller and the AppImage launcher point library and module paths at the files they
    ship. A browser started with those would load our libraries instead of its own and crash.
    """
    appdir = environment.get("APPDIR", "").rstrip("/")
    cleaned = {}
    for name, value in environment.items():
        original = environment.get(f"{name}_ORIG")
        if name.endswith("_ORIG") and name.removesuffix("_ORIG") in environment:
            continue
        if name in {"APPDIR", "APPIMAGE", "ARGV0", "OWD"} or name.startswith(("THERA_", "_PYI")):
            continue
        if original is not None:
            value = original
        elif name == "LD_LIBRARY_PATH" and "_PYI_ARCHIVE_FILE" in environment:
            continue
        if appdir and appdir in value:
            kept = [part for part in value.split(":") if part and not part.startswith(appdir)]
            if not kept:
                continue
            value = ":".join(kept)
        cleaned[name] = value
    return cleaned
