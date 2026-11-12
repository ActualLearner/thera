#!/usr/bin/env python3
"""Latency smoke test for the ticket-1 vertical slice.

Runs the configured path end to end — streaming STT, Groq Tier-1
planning, LinuxController dispatch of the resulting ActionSequence — and prints
the latency breakdown the ticket exists to measure.

Usage
-----
    cd backend
    GROQ_API_KEY=... .venv/bin/python scripts/latency_smoke.py "open youtube"

Audio is required for the real STT leg. Provide a 16 kHz mono 16-bit PCM WAV:

    ... scripts/latency_smoke.py "open youtube" --audio /path/to/utterance.wav

Without --audio the script asks the planner to use the transcript string
directly and *skips* the STT leg, reporting it as `skipped` — it does not fake a
latency number.

The script never mutates system state destructively: like `Pipeline`, it
refuses to dispatch sequences below `DEFAULT_MIN_CONFIDENCE`, and it runs
without a real STT leg unless audio is supplied — keep the utterance to
safe, idempotent targets (opening a URL is the intended demo).
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import wave
from pathlib import Path

from dotenv import load_dotenv

# Allow running from the repo without an editable install.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from thera.audio.stt import StreamingSTT  # noqa: E402
from thera.execution.executor import Executor  # noqa: E402
from thera.execution.linux import LinuxController  # noqa: E402
from thera.execution.pipeline import DEFAULT_MIN_CONFIDENCE  # noqa: E402
from thera.planning.tier1 import PlannerError, Tier1Planner  # noqa: E402


def _load_wav_pcm(path: str) -> bytes:
    with wave.open(path, "rb") as wav:
        if wav.getsampwidth() != 2 or wav.getnchannels() != 1:
            print(
                f"warning: expected 16-bit mono WAV; got "
                f"{wav.getsampwidth() * 8}-bit {wav.getnchannels()}-channel. "
                "Sending raw frames anyway.",
                file=sys.stderr,
            )
        return wav.readframes(wav.getnframes())


def _print_instructions() -> None:
    print(
        "GROQ_API_KEY is not set — planning cannot run.\n"
        "\n"
        "To run the end-to-end smoke test:\n"
        "  1. add GROQ_API_KEY to the checkout-root .env or export it\n"
        "  2. optionally add DEEPGRAM_API_KEY for streaming STT\n"
        "     (see .env.example for model and URL overrides)\n"
        "  3. re-run this script, ideally with --audio <16kHz-mono-wav> for the STT leg\n"
        "\n"
        "Without credentials, run the hermetic suite instead:\n"
        "  cd backend && .venv/bin/python -m pytest -q"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", nargs="?", default="open youtube")
    parser.add_argument("--audio", help="16 kHz mono 16-bit PCM WAV of the utterance")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="plan only; do not dispatch the ActionSequence to the OS",
    )
    args = parser.parse_args(argv)

    env_path = Path(os.getenv("THERA_ENV_PATH") or Path(__file__).resolve().parents[2] / ".env")
    try:
        load_dotenv(env_path, override=False, interpolate=False)
    except (OSError, UnicodeError) as exc:
        print(f"Environment file unavailable ({type(exc).__name__})", file=sys.stderr)
    if not os.getenv("GROQ_API_KEY"):
        _print_instructions()
        return 2

    planner = Tier1Planner()
    controller = LinuxController()

    print(f"model   : {planner.model}")
    print(f"base_url: {planner.base_url}")
    print(f"input   : {args.transcript!r}")
    print("-" * 60)

    # -- Request clock starts before the first measured stage --------------
    # `first_action` is defined as request-start -> first dispatch (same as
    # Pipeline), so the timer must cover STT + planning + execution start.
    request_start = time.perf_counter()

    # -- STT (only when audio is supplied) --------------------------------
    stt_ms: float | None = None
    transcript = args.transcript
    if args.audio:
        audio = _load_wav_pcm(args.audio)
        stt = StreamingSTT.from_env()
        start = time.perf_counter()
        try:
            transcript = stt.transcribe(audio)
            stt_ms = (time.perf_counter() - start) * 1000.0
        except NotImplementedError as exc:
            print(f"STT leg unavailable: {exc}", file=sys.stderr)
            print("Falling back to --transcript text for the planning leg.\n")
    else:
        print("STT leg: skipped (no --audio supplied)\n")

    # -- Planning ----------------------------------------------------------
    start = time.perf_counter()
    try:
        sequence = planner.plan(transcript)
    except PlannerError as exc:
        print(f"Tier-1 planning FAILED: {exc}")
        return 1
    planning_ms = (time.perf_counter() - start) * 1000.0

    print(f"transcript : {transcript}")
    print(f"confidence : {sequence.confidence}")
    print(f"rationale  : {sequence.rationale}")
    print("steps      :")
    for i, step in enumerate(sequence.steps, 1):
        print(f"  {i}. {step.tool} {step.args}")

    # -- Execution ---------------------------------------------------------
    first_action_ms: float | None = None

    def _on_first_dispatch(_ts: float) -> None:
        nonlocal first_action_ms
        first_action_ms = (time.perf_counter() - request_start) * 1000.0

    if args.dry_run:
        print("\n--dry-run: not dispatching to the OS")
    elif sequence.confidence < DEFAULT_MIN_CONFIDENCE:
        # Same gate as Pipeline: a low-confidence guess must not reach the
        # OS just because this is the diagnostic path.
        print(
            f"\nconfidence {sequence.confidence:.2f} below "
            f"{DEFAULT_MIN_CONFIDENCE:.2f} — not dispatching (pipeline gate)"
        )
    else:
        executor = Executor(controller, on_first_dispatch=_on_first_dispatch)
        report = executor.run_with_report(sequence)
        status = "OK" if report.succeeded else "FAILED"
        print(f"\nexecution: {status} ({len(report.results)} step(s))")
        for result in report.results:
            print(
                f"  exit={result.exit_code} ok={result.ok} "
                f"{result.stderr.strip()[:120]}"
            )

    # -- Breakdown ---------------------------------------------------------
    print("-" * 60)
    print("latency breakdown")
    print(f"  stt            : {'skipped' if stt_ms is None else f'{stt_ms:.1f} ms'}")
    print(f"  tier1_planning : {planning_ms:.1f} ms")
    if first_action_ms is not None:
        print(f"  first_action   : {first_action_ms:.1f} ms")
    else:
        # No dispatch happened (dry-run), so there is no honest number for
        # request-start -> first action. Report that instead of a proxy.
        print("  first_action   : n/a (no dispatch)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
