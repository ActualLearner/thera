"""A pretend Groq and pretend apps, for tests that run real processes."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

Event = dict[str, Any]


class PretendServer:
    """A small HTTP server with the two addresses the planner uses."""

    def __init__(self) -> None:
        self.plans: list[Event] = []
        self.status = 200
        self.seen: list[str] = []

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}/v1"

    def stop(self) -> None:
        self._server.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        lengths = [
            line.split(":")[1] for line in head.splitlines() if "content-length" in line.lower()
        ]
        body = await reader.readexactly(int(lengths[0])) if lengths else b""
        self.seen.append(head + body.decode())
        if head.startswith("GET /v1/models"):
            answer: Event = {"data": [{"id": "small"}, {"id": "whisper-x"}]}
        else:
            answer = {"choices": [{"message": {"content": json.dumps(self.plans.pop(0))}}]}
        text = json.dumps(answer).encode()
        writer.write(
            f"HTTP/1.1 {self.status} X\r\nContent-Length: {len(text)}\r\n"
            "Connection: close\r\n\r\n".encode()
            + text
        )
        await writer.drain()
        writer.close()


#: Name, categories, and a script that gets the opened address as "$1".
APPS = [
    (
        "Notebook",
        "Utility",
        "exec xterm -name notebook -class Notebook -T Notebook -e sh -c 'cat > ~/notebook'",
    ),
    ("Shell", "TerminalEmulator", "exec xterm -class Shell -T Shell"),
    ("Browser", "Network", 'echo "$1" >> ~/visited; exec xterm -class Browser -T "Page $1"'),
]


def install_apps(home: Path) -> None:
    entries = home / ".local/share/applications"
    entries.mkdir(parents=True, exist_ok=True)
    for name, categories, command in APPS:
        script = home / f"{name.lower()}.sh"
        script.write_text(f"#!/bin/sh\n{command}\n")
        script.chmod(0o755)
        (entries / f"{name.lower()}.desktop").write_text(
            f"[Desktop Entry]\nType=Application\nName={name}\nExec={script} %u\n"
            f"Categories={categories};\nMimeType=x-scheme-handler/https;inode/directory;\n"
        )
    (home / ".config").mkdir(exist_ok=True)
    (home / ".config/mimeapps.list").write_text(
        "[Default Applications]\n"
        "x-scheme-handler/https=browser.desktop\ninode/directory=browser.desktop\n"
    )
    for leftover in ("notebook", "visited"):
        (home / leftover).unlink(missing_ok=True)


async def until(condition: Callable[[], bool], seconds: float = 5) -> None:
    async with asyncio.timeout(seconds):
        while not condition():  # noqa: ASYNC110 - another process has to act
            await asyncio.sleep(0.03)
