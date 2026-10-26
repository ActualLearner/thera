#!/usr/bin/env python3
"""Real Agent Backend sidecar entry — what the Tauri shell spawns (ticket 18).

Constructs the full composition from settings via :func:`thera.composition.boot`
and runs the existing sidecar protocol, exactly as ``fake_backend.py`` frames
it (this is the same stdin/stdout surface the shell already speaks):

    stdout  → one JSON line per frame: frozen `HudEvent` dicts, the
              provisional queue snapshots `{"queue": [goal, ...]}`, and the
              ticket-15 chat/audit records `{"chat": {id, timestamp, kind, …}}`.
    stdin   → one JSON line per command: `{"type": "cancel_goal", "goal_id": …}`.

The machine seams (provider HTTP, controller runner, profile scan, X11, warm)
are the real defaults here — this file injects nothing. A missing
``TYPESAFE_API_KEY`` boots the honest degraded classifier (agrees-with-floor),
never a crash; a missing ``NEBIUS_API_KEY`` makes plans fail honestly per turn.

Goal entry: in this build goals arrive through the composition's
``CompositionApp`` surface — the voice/audio path that ticket 19 captures into
it (and ``--goal`` for dev scripts). Stdin carries only the shell protocol it
owns today (HUD cancel clicks); unknown lines degrade with a stderr note.

Run:  python3 backend/scripts/thera_backend.py [--settings PATH] [--goal TEXT]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TextIO

_REPO_BACKEND = Path(__file__).resolve().parents[1]
if str(_REPO_BACKEND) not in sys.path:
    sys.path.insert(0, str(_REPO_BACKEND))

from thera.composition import CompositionApp, boot  # noqa: E402
from thera.queue.deferred import InvalidSidecarCommand  # noqa: E402


def _stderr(message: str) -> None:
    sys.stderr.write(f"[thera-backend] {message}\n")
    sys.stderr.flush()


def stderr_note(note: str) -> None:
    """Public stderr note (the shell surfaces prefixed lines in the HUD log)."""
    _stderr(note)


def serve(app: CompositionApp, stdin: TextIO = sys.stdin) -> None:
    """The sidecar stdin loop: protocol lines only; dies on EOF (shell gone).
    """
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        outcome = app.stdin_command(line)
        # Visible outcomes are already on the wire via the queue's emit;
        # only invalid/degraded lines need the stderr note.
        if isinstance(outcome, InvalidSidecarCommand):
            _stderr(outcome.reason)
    _stderr("stdin EOF — shell is gone; sidecar exiting")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="thera-backend", description="Thera Agent Backend sidecar"
    )
    parser.add_argument(
        "--settings",
        type=Path,
        default=None,
        help="settings file (default: THERA_SETTINGS_PATH or ~/.thera/settings.json)",
    )
    parser.add_argument(
        "--goal",
        action="append",
        default=[],
        help="dev affordance: run this typed goal through the real pipeline "
        "once at boot, before serving stdin (repeatable, FIFO)",
    )
    args = parser.parse_args(argv)
    if not (_REPO_BACKEND / "thera" / "composition.py").exists():
        _stderr(
            f"thera package not found beside {_REPO_BACKEND}; check your checkout"
        )
        return 2

    composed = boot(settings_path=args.settings)

    # Honest boot notes (no fabricated health): key state + own-machine risk flags.
    if composed.classifier.api_key:
        _stderr("classifier: live TYPESAFE key found")
    else:
        _stderr(
            "classifier: DEGRADED — no TYPESAFE_API_KEY; interrupt labels "
            "agree with the VAD floor (accelerator-only), no fabricated confidence"
        )
    if not composed.planner.api_key:
        _stderr(
            "tier-1: no NEBIUS_API_KEY; typed goals fail honestly per turn "
            "(STOPPED + verdict record), never fabricated plans"
        )
    _stderr(
        "machine-risk flags: prewarm_cdp="
        f"{'on' if composed.warm else 'off'} native_x11="
        f"{'on' if composed.x11_pool else 'off'} "
        "(spawn fallback stays exact when off)"
    )

    for goal in args.goal:
        _stderr(f"dev typed goal: {goal!r}")
        composed.app.invoke(goal)

    _stderr("real backend up — serving sidecar protocol (stdin cancels; goal entry via ticket-19 audio path)")

    serve(composed.app)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
