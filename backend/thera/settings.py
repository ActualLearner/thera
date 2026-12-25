"""Settings and keys, kept as two small JSON files in Thera's folder.

Both files are read once at start and replaced whole on every change, so a crash leaves the
old or the new version, never half of one.
"""

import json
import logging
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import msgspec

log = logging.getLogger(__name__)

Provider = Literal["planner", "speech"]
KeySource = Literal["environment", "file", "none"]

#: An exported variable wins over a stored key.
KEY_VARIABLES: dict[Provider, str] = {"planner": "GROQ_API_KEY", "speech": "DEEPGRAM_API_KEY"}

Shortcut = Literal["Ctrl+Space", "Ctrl+Alt+Space", "Super+Space", "Alt+Space", "F9", "none"]


class Settings(msgspec.Struct, frozen=True, kw_only=True):
    """Everything the user can change, with the values a new install starts with."""

    theme: Literal["system", "light", "dark"] = "system"
    shortcut: Shortcut = "Ctrl+Space"
    #: Start listening when the shortcut brings Thera up.
    voice: bool = True
    #: Let the planner see window titles, not only which apps are open.
    share_titles: bool = True
    planner_url: str = "https://api.groq.com/openai/v1"
    planner_model: str = "openai/gpt-oss-20b"
    deepgram_model: str = "nova-3"
    whisper_model: str = "whisper-large-v3-turbo"


def thera_home(environment: Mapping[str, str] = os.environ) -> Path:
    """The folder for settings, keys, history and the log: ~/.thera unless THERA_HOME says."""
    return Path(environment.get("THERA_HOME") or Path.home() / ".thera")


class SettingsStore:
    """The settings file. A value that no longer fits falls back to its default."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self.current = self._read()

    def change(self, name: str, value: object) -> Settings:
        """Set one setting and save. Raises ValueError with a readable reason."""
        fields = msgspec.structs.asdict(self.current)
        if name not in fields:
            raise ValueError(f"There is no setting called {name}.")
        if isinstance(value, str):
            value = value.strip()
        if name == "planner_url" and not str(value).startswith(("https://", "http://")):
            raise ValueError("The server address has to start with https:// or http://.")
        if value == "":
            value = getattr(Settings(), name)
        try:
            self.current = msgspec.convert({**fields, name: value}, Settings)
        except msgspec.ValidationError:
            raise ValueError(f"That is not a valid value for {name}.") from None
        write_json(self._path, msgspec.structs.asdict(self.current), 0o644)
        return self.current

    def _read(self) -> Settings:
        settings = Settings()
        for name, value in read_json(self._path).items():
            if name in Settings.__struct_fields__:
                try:
                    fields = {**msgspec.structs.asdict(settings), name: value}
                    settings = msgspec.convert(fields, Settings)
                except msgspec.ValidationError:
                    log.warning("ignored an invalid value for %s in settings.json", name)
        return settings


class KeyStore:
    """API keys: from the environment, or from a file only the user can read."""

    def __init__(self, path: Path, environment: Mapping[str, str] = os.environ) -> None:
        self._path = path
        self._environment = environment
        stored = read_json(path)
        # Before 1.0 the speech key was stored as "stt".
        self._stored: dict[str, str] = {
            "planner": str(stored.get("planner") or ""),
            "speech": str(stored.get("speech") or stored.get("stt") or ""),
        }

    def get(self, provider: Provider) -> str:
        return self._exported(provider) or self._stored[provider]

    def source(self, provider: Provider) -> KeySource:
        if self._exported(provider):
            return "environment"
        return "file" if self._stored[provider] else "none"

    def set(self, provider: Provider, key: str) -> None:
        """Store a key, or remove it with an empty one."""
        key = key.strip()
        if any(not c.isprintable() or c.isspace() for c in key):
            raise ValueError("A key has no spaces or line breaks in it.")
        self._stored[provider] = key
        write_json(self._path, {k: v for k, v in self._stored.items() if v}, 0o600)

    def _exported(self, provider: Provider) -> str:
        return self._environment.get(KEY_VARIABLES[provider], "").strip()


def read_json(path: Path) -> dict[str, Any]:
    """The file's object; empty when there is none. A broken file is set aside, not lost."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict):
            return value
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    log.warning("%s cannot be read and was set aside", path.name)
    try:
        path.replace(path.with_suffix(".broken"))
    except OSError:
        log.warning("%s could not be set aside", path.name)
    return {}


def write_json(path: Path, value: Mapping[str, object], mode: int) -> None:
    """Replace the file in one step. It never exists with wider permissions than `mode`."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(f".{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with open(descriptor, "w", encoding="utf-8") as file:
        json.dump(value, file, indent=2)
        file.write("\n")
    temporary.replace(path)
