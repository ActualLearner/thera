#!/usr/bin/env python3
"""Real Agent Backend sidecar entry — what the Tauri shell spawns.

Constructs the full composition from settings via :func:`thera.composition.boot`
and runs the existing sidecar protocol, exactly as ``fake_backend.py`` frames
it (this is the same stdin/stdout surface the shell already speaks):

    stdout  → one JSON line per frame: frozen `HudEvent` dicts, the
              provisional queue snapshots `{"queue": [goal, ...]}`, and the
              ticket-15 chat/audit records `{"chat": {id, timestamp, kind, …}}`.
    stdin   → one JSON line per command:
              `{"type": "cancel_goal", "goal_id": …}` (HUD click),
              `{"type": "invoke", "goal": …}` (runtime typed-goal entry),
              `{"type": "utterance", "transcript": …}`
              (transcript-level barge-in, as ticket 10 shipped it).

The machine seams (provider HTTP, controller runner, profile scan, X11, warm)
are the real defaults here — this file injects nothing. The classifier-leg
boot note (live TypeSafe key / Groq fallback / no-key degraded floor) comes
from `boot` itself (ticket 23); a missing ``GROQ_API_KEY`` makes plans fail
honestly per turn. Voice capture (ticket 19) starts only behind the
``voice_capture`` settings flag with the ``[audio]`` extra importable; any of
its failures degrade with one honest stderr line and the typed path stays
fully functional.

Run:  python3 backend/scripts/thera_backend.py [--settings PATH] [--goal TEXT]
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import TextIO

from dotenv import load_dotenv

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

    # Explicit exports win; dotenv syntax is parsed, never executed or expanded.
    env_path = Path(os.environ.get("THERA_ENV_PATH") or _REPO_BACKEND.parent / ".env")
    try:
        load_dotenv(env_path, override=False, interpolate=False)
    except (OSError, UnicodeError) as exc:
        _stderr(f"environment file unavailable ({type(exc).__name__}); using exports and stored keys")
    composed = boot(settings_path=args.settings)

    # Honest boot notes (no fabricated health): the classifier-leg note
    # (live key / Groq fallback / degraded floor) is emitted by `boot`
    # itself, which knows which leg it selected (ticket 23).
    if not composed.planner.api_key:
        _stderr(
            "tier-1: no GROQ_API_KEY; typed goals fail honestly per turn "
            "(STOPPED + verdict record), never fabricated plans"
        )
    _stderr(
        "machine-risk flags: prewarm_cdp="
        f"{'on' if composed.warm else 'off'} native_x11="
        f"{'on' if composed.x11_pool else 'off'} "
        "(spawn fallback stays exact when off)"
    )

    # Voice capture (ticket 19): boot already logged the enabled/degraded
    # line via the composition; here only the off-state note is added.
    if not composed.settings.values.voice_capture:
        _stderr(
            "voice capture: off (settings flag voice_capture=false; "
            "enable it in ~/.thera/settings.json plus the [audio] extra)"
        )

    for goal in args.goal:
        _stderr(f"dev typed goal: {goal!r}")
        composed.app.invoke(goal)

    _stderr(
        "real backend up — serving sidecar protocol "
        "(stdin: HUD cancels, typed-goal invoke, utterance barge-in)"
    )

    serve(composed.app)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        pass
