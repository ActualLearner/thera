#!/usr/bin/env python3
"""Fake Agent Backend for the Tauri shell (ticket 02).

Speaks the provisional sidecar protocol the Desktop Shell expects:

    stdout  → one JSON line per frame: frozen `HudEvent` dicts, the
              provisional queue snapshots `{"queue": [goal, ...]}`, and the
              ticket-15 chat/audit records `{"chat": {id, timestamp, kind, …}}`.
    stdin   → one JSON line per command: `{"type": "cancel_goal", "goal_id": …}`.

No STT, no classifier, no Nebius — a deterministic replay of the demo story
(src/hud/demo.js) plus two queued goals, used only to verify tray + HUD + IPC
end-to-end before the real backend exists (ticket 03+). Any crash here is a
supervision test, not lost data.

Run: `python3 backend/scripts/fake_backend.py`
"""

from __future__ import annotations

import json
import signal
import sys
import threading
import time
from typing import Any, Callable

# Pause between frames so the HUD state machine is visible to a human.
STEP_PAUSE = 1.2
LOCK = threading.Lock()

_queue: list[dict[str, str]] = []  # backend-assigned stable ids ride the wire


def emit(payload: dict[str, Any]) -> None:
    with LOCK:
        sys.stdout.write(json.dumps(payload) + "\n")
        sys.stdout.flush()


def emit_queue() -> None:
    emit({"queue": [dict(item) for item in _queue]})


def enqueue(goal: str) -> None:
    if len(_queue) < 5:
        _queue.append({"id": _next_id(), "goal": goal})
    emit_queue()


_id_counter = 0


def _next_id() -> str:
    global _id_counter
    _id_counter += 1
    return f"b{_id_counter}"


_chat_counter = 0


def chat(**fields: Any) -> dict[str, Any]:
    """One chat/audit record frame in the ticket-15 wire shape.

    Ids/timestamps are demo-local (this script IS the fake backend); the real
    pipeline owns them via `thera.chatlog.ChatLog`.
    """
    global _chat_counter
    _chat_counter += 1
    return {
        "chat": {
            "id": f"demo-{_chat_counter}",
            "timestamp": time.time() + _chat_counter * 1e-6,
            **fields,
        }
    }


def action(
    index: int,
    total: int,
    tool: str,
    args: dict[str, Any],
    *,
    ok: bool = True,
    exit_code: int = 0,
    stderr: str = "",
) -> dict[str, Any]:
    return chat(
        kind="action",
        step_index=index,
        step_total=total,
        step={"tool": tool, "args": args},
        ok=ok,
        exit_code=exit_code,
        stdout="",
        stderr=stderr,
        reason=None,
    )


def cancel(goal_id: str) -> None:
    """Drop the queued goal with this backend-assigned id. Unknown ids no-op."""
    with LOCK:
        for i, item in enumerate(_queue):
            if item["id"] == goal_id:
                _queue.pop(i)
                break
    emit_queue()


def _stderr(message: str) -> None:
    sys.stderr.write(f"[fake-backend] {message}\n")
    sys.stderr.flush()


def read_commands() -> None:
    """Consume stdin commands forever; dies with the shell when stdin EOFs."""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            cmd = json.loads(line)
        except json.JSONDecodeError:
            _stderr(f"unparsable command {line[:80]!r}")
            continue
        if cmd.get("type") == "cancel_goal":
            cancel(str(cmd.get("goal_id")))
        else:
            _stderr(f"unknown command {cmd!r}")


def demo_script(enqueue_fn: Callable[[str], None]) -> list[dict[str, Any]]:
    """The story the demo.js script tells, with two goals queued mid-flight."""
    steps = [
        {"tool": "xdg-open", "args": {"target": "https://open.spotify.com"}},
        {"tool": "bash", "args": {"command": "spotify"}},
        {"tool": "bash", "args": {"command": "flatpak run com.spotify.Client"}},
    ]
    return [
        {"state": "listening", "transcript": "open Spotify and play my playlist"},
        chat(kind="transcript", text="open Spotify and play my playlist"),
        {"state": "executing", "step_index": 1, "step_total": 3, "detail": "xdg-open https://open.spotify.com"},
        chat(
            kind="plan",
            rationale="Open the web player, then the desktop app as a fallback.",
            confidence=0.88,
            steps=steps,
        ),
        action(1, 3, steps[0]["tool"], steps[0]["args"]),
        {"state": "executing", "step_index": 2, "step_total": 3, "detail": "bash spotify"},
        action(
            2,
            3,
            steps[1]["tool"],
            steps[1]["args"],
            ok=False,
            exit_code=127,
            stderr="spotify: command not found",
        ),
        {"state": "trying_again", "detail": "spotify exited 127 (command not found) — Tier 2 is replanning"},
        {"state": "executing", "step_index": 3, "step_total": 3, "detail": "bash flatpak run com.spotify.Client"},
        action(3, 3, steps[2]["tool"], steps[2]["args"]),
        {"state": "done", "detail": "All steps completed"},
        chat(kind="verdict", succeeded=True, detail=None),
    ]


def run() -> None:
    threading.Thread(target=read_commands, daemon=True).start()
    _stderr("fake backend up — replaying demo story")

    for frame in demo_script(enqueue):
        emit(frame)
        if frame.get("state") == "trying_again":
            enqueue("when you're done, open Gmail")
            time.sleep(0.2)
            enqueue("after that, mute notifications")
        if "chat" in frame:
            # Record frames accompany their HUD event; don't stretch the demo.
            continue
        time.sleep(STEP_PAUSE)

    _stderr("demo replay done; listening for cancel commands (Ctrl-C to exit)")
    # Keep the process alive; supervision kills it with the shell.
    signal.pause()


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
