"""The whole backend as the window runs it: a process, JSON lines and a pretend Groq."""

import asyncio
import json
import os
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from tests.pretend import Event, PretendServer

KEY = "sk-made-up-key-for-tests"


class Backend:
    """A running `python -m thera` with an empty home folder and no display."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.events: list[Event] = []

    async def start(self) -> None:
        environment = {
            "HOME": str(self.folder),
            "THERA_HOME": str(self.folder / "thera"),
            "PATH": os.environ["PATH"],
            "THERA_AUDIO_COMMAND": "false",
        }
        self._process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "thera",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            env=environment,
            limit=1_000_000,
        )

    def send(self, kind: str, **fields: object) -> None:
        self.write(json.dumps({"type": kind, **fields}))

    def write(self, line: str) -> None:
        assert self._process.stdin
        self._process.stdin.write(line.encode() + b"\n")

    async def until(self, kind: str, fits: Callable[[Event], bool] = lambda _: True) -> Event:
        assert self._process.stdout
        async with asyncio.timeout(10):
            while line := await self._process.stdout.readline():
                event: Event = json.loads(line)
                self.events.append(event)
                if event["type"] == kind and fits(event):
                    return event
        raise AssertionError(f"the backend ended before it sent {kind}")

    async def stop(self) -> int:
        """Close its stdin, as a window that goes away does."""
        assert self._process.stdin
        self._process.stdin.close()
        async with asyncio.timeout(5):
            return await self._process.wait()


@pytest.fixture
async def backend(tmp_path: Path) -> AsyncIterator[Backend]:
    backend = Backend(tmp_path)
    await backend.start()
    yield backend
    assert await backend.stop() == 0


async def test_a_new_install_says_what_is_missing(backend: Backend) -> None:
    backend.send("hello")
    status = await backend.until("status")
    assert status["providers"]["planner"]["source"] == "none"
    assert status["no_voice"] == "Voice needs a Groq or Deepgram key."
    assert "cannot reach your screen" in status["no_control"]
    history = await backend.until("history")
    assert (history["turns"], history["total"]) == ([], 0)
    backend.send("submit", goal="hello")
    turn = await backend.until("turn", lambda turn: turn["state"] == "failed")
    assert turn["error"] == "Add a Groq key in Settings to get started."


async def test_from_a_key_to_a_finished_goal(backend: Backend, server: PretendServer) -> None:
    address = await server.start()
    backend.send("change_setting", name="planner_url", value=address)
    backend.send("set_key", provider="planner", key=KEY)
    status = await backend.until(
        "status", lambda s: s["providers"]["planner"]["state"] == "working" and s["models"]
    )
    assert status["models"] == ["small"]
    assert status["providers"]["planner"]["hint"] == "ests"

    server.plans = [{"reply": "Here it is.", "steps": [{"action": "run_command", "target": "ls"}]}]
    (backend.folder / "cv.pdf").touch()
    backend.send("submit", goal="what is in my home folder")
    turn = await backend.until("turn", lambda turn: turn["state"] == "done")
    assert turn["steps"] == [{"label": "Run ls", "state": "done", "detail": "cv.pdf\nthera"}]
    saved = await backend.until("history")
    assert saved["total"] == 1
    assert f"Bearer {KEY}" in server.seen[-1]
    assert str(backend.folder) not in server.seen[-1]

    backend.send("search_history", query="home")
    assert len((await backend.until("history"))["turns"]) == 1
    backend.send("delete_turn", id=turn["id"])
    assert (await backend.until("history"))["total"] == 0
    backend.send("clear_history")
    await backend.until("history")

    said = json.dumps(backend.events) + (backend.folder / "thera/log.txt").read_text()
    assert KEY not in said


async def test_a_groq_key_stays_with_groq(tmp_path: Path, server: PretendServer) -> None:
    (tmp_path / "thera").mkdir()
    (tmp_path / "thera/keys.json").write_text(json.dumps({"planner": KEY}))
    backend = Backend(tmp_path)
    await backend.start()
    backend.send("change_setting", name="planner_url", value=await server.start())
    status = await backend.until(
        "status", lambda s: s["providers"]["planner"]["state"] == "working"
    )
    assert status["providers"]["planner"]["source"] == "none"
    assert server.seen
    assert KEY not in "".join(server.seen)
    assert await backend.stop() == 0


async def test_a_question_waits_for_its_answer(backend: Backend, server: PretendServer) -> None:
    backend.send("change_setting", name="planner_url", value=await server.start())
    step = {"action": "open_url", "target": "https://unknown.example"}
    server.plans = [{"reply": "", "steps": [step]}] * 2
    backend.send("submit", goal="one")
    turn = await backend.until("turn", lambda turn: turn["state"] == "asking")
    assert turn["questions"] == [
        {"label": "Open unknown.example", "reason": "You did not name this site."}
    ]
    backend.send("submit", goal="two")
    queue = await backend.until("queue", lambda queue: queue["goals"])
    backend.send("unqueue", id=queue["goals"][0]["id"])
    await backend.until("queue", lambda queue: not queue["goals"])
    backend.send("answer", turn=turn["id"], allow=False)
    await backend.until("turn", lambda turn: turn["state"] == "failed")
    backend.send("submit", goal="three")
    await backend.until("turn", lambda turn: turn["state"] == "asking")
    backend.send("run_next")
    backend.send("stop")
    await backend.until("turn", lambda turn: turn["state"] == "stopped")


async def test_a_refused_key_is_reported(backend: Backend, server: PretendServer) -> None:
    server.status = 401
    backend.send("change_setting", name="planner_url", value=await server.start())
    status = await backend.until(
        "status", lambda s: s["providers"]["planner"]["state"] == "failing"
    )
    assert "did not accept the key" in status["providers"]["planner"]["detail"]


async def test_bad_input_never_ends_the_backend(backend: Backend) -> None:
    backend.write("not json")
    backend.write('{"type": "launch_missiles"}')
    backend.write('{"type": "submit"}')
    backend.send("change_setting", name="theme", value="pink")
    assert (await backend.until("notice"))["text"] == "That is not a valid value for theme."
    backend.send("set_key", provider="planner", key="two words")
    assert "no spaces" in (await backend.until("notice"))["text"]
    backend.send("start_on_login", on=True)
    assert "Only an installed Thera" in (await backend.until("notice"))["text"]
    backend.send("listen")
    assert "Voice needs" in (await backend.until("notice"))["text"]
    backend.send("cancel_listening")
    backend.send("hello")
    await backend.until("status")


async def test_a_silent_microphone_is_explained(backend: Backend) -> None:
    backend.send("set_key", provider="planner", key="gsk_made_up_key_for_tests")
    backend.send("listen")
    off = await backend.until("microphone", lambda event: event["state"] == "off")
    assert "gave no sound" in off["problem"]
