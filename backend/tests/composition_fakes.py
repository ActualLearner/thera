"""Hermetic fakes for the composition-root tests (ticket 18).

The booted composition is the real thing: the fakes here replace only the
external-machine seams (provider HTTP, controller subprocess runner, machine
profile scan) so no test touches the network, spawns a process, or sleeps.
Every gate is a counted Event, never a poll.
"""

from __future__ import annotations

import json
import subprocess
import threading
from typing import Any, Callable

from thera.memory.pc_profile import PcProfile


# ---------------------------------------------------------------------------
# Provider HTTP fakes
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int, payload: dict) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


class FakeHttpClient:
    """One canned reply per ``post`` call, FIFO; an extra call degrades."""

    def __init__(self, *replies: dict | Exception) -> None:
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"url": url, **kwargs})
        if not self.replies:
            raise AssertionError(
                f"no canned HTTP reply left for {url!r} "
                f"(request body {kwargs.get('json')!r})"
            )
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return FakeResponse(200, reply)


# ---------------------------------------------------------------------------
# Provider wire shapes (as the real services put them on the wire)
# ---------------------------------------------------------------------------


def tier1_plan_reply(
    steps: list[dict[str, Any]], confidence: float = 0.9, rationale: str = "plan"
) -> dict:
    """A Nebius chat-completion whose content is a valid ActionSequence."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {"steps": steps, "confidence": confidence, "rationale": rationale}
                    ),
                }
            }
        ]
    }


def classifier_label_reply(choice: str) -> dict:
    """A TypeSafe answers-shaped reply with one interrupt choice."""
    return {
        "model": "jev-test",
        "answers": {
            "interrupt": {
                "type": "choice",
                "choice": choice,
                "confidence": 0.9,
                "probabilities": {choice: 0.9},
            }
        },
        "usage": {},
    }


def groq_verdict_reply(action: str, complete: bool) -> dict:
    """A Groq OpenAI-compatible chat completion whose content is the strict
    ``thera_verdict`` JSON — the exact research-dot-curl response shape the
    Groq client consumes (research doc, verified 2026-10-26)."""
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": json.dumps({"action": action, "complete": complete}),
                }
            }
        ]
    }


# ---------------------------------------------------------------------------
# Controller runner fake (Runner-compatible, with the ticket-10 kill seam)
# ---------------------------------------------------------------------------


class GatedRunner:
    """Runner fake whose calls may block until ``proceed`` is set.

    ``block_on_call`` (1-based, against the calls this runner instance sees)
    selects which execute call blocks. ``arrived(n)`` returns the event that
    fires when call ``n`` reaches the runner. ``kill`` is the ticket-10 abort
    path: it records the call and unblocks the running step by default.
    """

    def __init__(
        self,
        block_on_call: int = 0,
        release_on_kill: bool = True,
    ) -> None:
        self.block_on_call = block_on_call
        self.release_on_kill = release_on_kill
        self.arrivals: dict[int, threading.Event] = {}
        self.proceed = threading.Event()
        self.calls: list[list[str]] = []
        self.kill_calls = 0

    def __call__(
        self, argv: list[str], timeout: float, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess:
        self.calls.append(argv)
        number = len(self.calls)
        event = self.arrivals.setdefault(number, threading.Event())
        if number == self.block_on_call:
            event.set()
            self.proceed.wait()
        else:
            event.set()
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    def arrived(self, call_number: int) -> threading.Event:
        return self.arrivals.setdefault(call_number, threading.Event())

    def kill(self) -> bool:
        self.kill_calls += 1
        if self.release_on_kill:
            self.proceed.set()
        return True


# ---------------------------------------------------------------------------
# Machine-profile fake
# ---------------------------------------------------------------------------


def canned_profile_factory() -> Callable[[], PcProfile]:
    """A deterministic ``build_default_pc_profile`` replacement."""

    def build() -> PcProfile:
        return PcProfile(desktop_apps=[], path_binaries=[], common_dirs=[], flatpak_apps=[])

    return build
