#!/usr/bin/env python3
"""In-process boot smoke for the real composition (ticket 18, AC 2).

Runs the REAL boot composition end to end, in this process, and drives one
scripted typed goal through the real protocol loop:

    typed goal in → chat records (transcript/plan/action) + verdict out
    → second goal said mid-sequence, queued on the deferred queue
    → drained FIFO after the sequence → assertions on the real stdout frames

Nothing is faked *as the app*: ``thera.composition.boot`` is the same call the
real sidecar entry (``backend/scripts/thera_backend.py``) makes. Only the
machine-external seams are replaced, with the SAME fakes the hermetic tests
use (``tests.composition_fakes``): canned provider HTTP, a gated controller
runner, a canned profile scan, and a captured frame write. So there is no
network, no subprocess, no sleep — and no display/Tauri window either; what
still needs the live shell is listed in ticket 18's honest-caveats.

Settings / memory / PC-profile land in a throwaway temp dir so a real machine
is never touched; pass ``--settings PATH`` to pin them instead.

Run:  python backend/scripts/smoke_boot.py
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

# scripts/ is not a package; reach the repo backend dir for thera + tests.
_REPO_BACKEND = Path(__file__).resolve().parents[1]
if str(_REPO_BACKEND) not in sys.path:
    sys.path.insert(0, str(_REPO_BACKEND))

from tests.composition_fakes import (  # noqa: E402
    FakeHttpClient,
    GatedRunner,
    canned_profile_factory,
    classifier_label_reply,
    tier1_plan_reply,
)
from thera.composition import Composition, ProviderSeams, boot  # noqa: E402


def _stderr(message: str) -> None:
    sys.stderr.write(f"[smoke-boot] {message}\n")
    sys.stderr.flush()


def _chat_frames(booted_lines: list[str]) -> list[dict[str, Any]]:
    return [
        frame["chat"] for frame in map(json.loads, booted_lines) if "chat" in frame
    ]


def _queue_frames(booted_lines: list[str]) -> list[list[dict[str, str]]]:
    return [
        frame["queue"] for frame in map(json.loads, booted_lines) if "queue" in frame
    ]


def _hud_state_frames(booted_lines: list[str]) -> list[dict[str, Any]]:
    """HudEvent frames: JSON objects with a ``state`` key (ticket-02 shape)."""
    return [
        frame
        for frame in map(json.loads, booted_lines)
        if isinstance(frame, dict) and "state" in frame
    ]


def run() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--settings", type=Path, default=None)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="thera-smoke-") as tmp:
        tmp_path = Path(tmp)
        lines: list[str] = []

        # The goal-1 plan blocks inside the runner so the second goal can be
        # said (and queued) *mid-sequence*, exactly as a live turn would see.
        runner = GatedRunner(block_on_call=1)
        tier1 = FakeHttpClient(
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo one"}}]),
            tier1_plan_reply([{"tool": "bash", "args": {"command": "echo gmail"}}]),
        )
        interrupt_classifier = FakeHttpClient(classifier_label_reply("enqueue"))

        composed: Composition = boot(
            args.settings
            if args.settings is not None
            else tmp_path / "settings.json",
            episodes_path=tmp_path / "memory" / "episodes.db",
            profile_path=tmp_path / "pc_profile.json",
            classifier_api_key="smoke-classifier-key",
            tier1_api_key="smoke-tier1-key",
            seams=ProviderSeams(
                tier1_http=tier1,
                classifier_http=interrupt_classifier,
                controller_runner=runner,
                profile_builder=canned_profile_factory(),
                memory_snapshot=lambda: None,
                frame_write=lines.append,
            ),
        )

        if not composed.classifier.api_key:
            _stderr(
                "DEGRADED classifier (no TYPESAFE_API_KEY): interrupt labels "
                "agree with the VAD floor; no fabricated confidence."
            )
        _stderr(
            f"boot ok: settings={composed.settings.path.name} "
            f"queue_wired={composed.app.queue_length() == 0} "
            f"warm={'on' if composed.warm else 'off'} "
            f"x11={'on' if composed.x11_pool else 'off'}"
        )

        # --- the scripted turn: real protocol loop, real frames ------------
        result_box: list = []

        def run_goal() -> None:
            result_box.append(composed.app.invoke("open Spotify and play my playlist"))

        worker = threading.Thread(target=run_goal, name="smoke-invoke", daemon=True)
        worker.start()
        runner.arrived(1).wait()
        outcome = composed.app.utterance("when you can, also open Gmail")
        if not getattr(outcome, "enqueued", False):
            raise AssertionError(f"mid-flight goal was not queued: {outcome!r}")
        runner.proceed.set()
        worker.join()

        result = result_box[0]
        if not result.succeeded:
            raise AssertionError(f"goal-1 turn failed: {result.error!r}")
        if composed.app.queue_length() != 0:
            raise AssertionError("deferred queue did not drain after the sequence")

        # --- assertions over the REAL stdout frames -------------------------
        chats = _chat_frames(lines)
        kinds = [record["kind"] for record in chats]
        if "transcript" not in kinds or "verdict" not in kinds:
            raise AssertionError(f"chat records incomplete: {kinds!r}")
        verdict = next(
            record for kind, record in zip(kinds, chats) if kind == "verdict"
        )
        if verdict.get("succeeded") is not True:
            raise AssertionError(f"verdict did not succeed: {verdict!r}")
        first_record = chats[0]
        if verdict["timestamp"] < first_record["timestamp"]:
            raise AssertionError("verdict record precedes the transcript")

        goals_ran = runner.calls
        if ["bash", "-c", "echo one"] not in goals_ran:
            raise AssertionError(f"goal-1 step never reached the runner: {goals_ran!r}")
        if ["bash", "-c", "echo gmail"] not in goals_ran:
            raise AssertionError(
                f"queued goal never drained through the runner: {goals_ran!r}"
            )

        snapshots = _queue_frames(lines)
        if not snapshots or snapshots[-1] != []:
            raise AssertionError(f"queue never drained on the wire: {snapshots!r}")
        filled = [goal for snapshot in snapshots for goal in snapshot]
        gmail_on_wire = [
            goal for goal in filled if "gmail" in goal.get("goal", "").lower()
        ]
        if not gmail_on_wire:
            raise AssertionError(f"queued goal never hit the wire: {snapshots!r}")
        if set(gmail_on_wire[0]) != {"id", "goal"}:
            raise AssertionError(
                "queue wire shape violates ticket-11 (expected only id+goal): "
                f"{gmail_on_wire[0]!r}"
            )

        hud = _hud_state_frames(lines)
        states = [frame["state"] for frame in hud]
        for expected in ("executing",):
            if expected not in states:
                raise AssertionError(f"HudEvent stream missing {expected!r}: {states!r}")

        _stderr(
            "smoke ok: chat records on stdout "
            f"({len(chats)} records), {len(hud)} HudEvent frames, queue "
            f"mid-flight enqueued → drained FIFO on the wire (ticket-11 shape)."
        )
        _stderr(
            "honest scope: this smoke is in-process with canned provider HTTP "
            "and a gated runner — it cannot measure live provider latency, "
            "spawn real tool processes, or see the Tauri window; the live "
            "shell/mic/desktop acceptance is ticket 19's runbook."
        )


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
