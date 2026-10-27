#!/usr/bin/env python3
"""Jev (TypeSafe) / Groq classifier latency probe — measures the <100ms claim.

Ticket 3 / ADR-0007 (addendum 2026-10-26): the hosted classifier's latency
target is <100ms typical-case, and measured p50/p99 gate the migration from
provisional thresholds (endpointing + dispatch confidence). This probe runs
the *real* client against the live endpoint and prints honest per-call wall
time (p50/p99/min/max) plus the answers and confidences. It never fakes a
number.

HONESTY: until a real key exists on this machine, p50/p99 remain unverified
— the script prints setup instructions and exits cleanly instead.

Usage
-----
    cd backend
    TYPESAFE_API_KEY=... .venv/bin/python scripts/classifier_probe.py \
        "stop — actually, open Firefox instead" --calls 10

    --question {interrupt,complete,both}   default `both` for Jev, which is
                                           the packed one-call shape from
                                           ADR-0007 (both questions evaluated
                                           in parallel on the same state).
    --provider {typesafe,groq}             default: auto by env presence —
                                           `TYPESAFE_API_KEY` else
                                           `GROQ_API_KEY` (the ticket-23
                                           free fallback; one strict-schema
                                           POST returns both verdicts, its
                                           confidence is uncalibrated).
"""

from __future__ import annotations

import argparse
import math
import os
import sys
import time

# Allow running from the repo without an editable install.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from thera.classifier import GroqClassifierClient, JevClassifierClient  # noqa: E402
from thera.classifier.groq_client import ENV_API_KEY as GROQ_API_KEY  # noqa: E402
from thera.classifier.jev_client import (  # noqa: E402
    COMPLETE_QUESTION,
    INTERRUPT_QUESTION,
    ENV_API_KEY as TYPESAFE_API_KEY,
)

DEFAULT_TRANSCRIPT = "stop — actually, open Firefox instead"

QUESTION_CHOICES = ("interrupt", "complete", "both")
PROVIDER_CHOICES = ("typesafe", "groq")

_ANY_KEY = "no hosted key: export TYPESAFE_API_KEY or GROQ_API_KEY"


def _print_instructions() -> None:
    print(
        f"Neither {TYPESAFE_API_KEY} nor {GROQ_API_KEY} is set — the probe "
        "cannot call either classifier provider.\n"
        "\n"
        "To run the latency probe:\n"
        "  * Jev (TypeSafe) — the calibrated primary (early-access; join the\n"
        "    waitlist early, docs/adr/0007-classifier-provider.md):\n"
        f"      export {TYPESAFE_API_KEY}=<your-key>\n"
        "  * Groq — the free fallback (ticket 23; free account, no card):\n"
        f"      export {GROQ_API_KEY}=<your-key>\n"
        "    (its p50/p99, once measured, still leave its confidence\n"
        "     uncalibrated — generator self-reports, not calibrated numbers)\n"
        "  then re-run, e.g.:\n"
        "     GROQ_API_KEY=... .venv/bin/python scripts/classifier_probe.py \\\n"
        '         "stop — actually, open Firefox instead" --calls 10\n'
        "\n"
        "Without a key, run the hermetic suite instead:\n"
        "  cd backend && .venv/bin/python -m pytest -q"
    )


def _percentile(sorted_ms: list[float], q: float) -> float:
    """Nearest-rank percentile on a pre-sorted list."""
    index = max(0, math.ceil(q * len(sorted_ms)) - 1)
    return sorted_ms[index]


def _select_provider(requested: str | None) -> str | None:
    """Explicit choice wins; otherwise auto by env presence (typesafe first)."""
    if requested is not None:
        return requested
    if os.getenv(TYPESAFE_API_KEY):
        return "typesafe"
    if os.getenv(GROQ_API_KEY):
        return "groq"
    return None


def _run_once(client: JevClassifierClient | GroqClassifierClient, transcript: str, question: str) -> tuple[float, dict]:
    """One round trip; returns (latency_ms, answer-or-degraded-reason dict)."""
    keys = (
        (INTERRUPT_QUESTION, COMPLETE_QUESTION)
        if question == "both"
        else (INTERRUPT_QUESTION,) if question == "interrupt" else (COMPLETE_QUESTION,)
    )
    start = time.perf_counter()
    answers = client.evaluate(transcript, keys)
    latency_ms = (time.perf_counter() - start) * 1000.0
    return latency_ms, dict(answers)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", nargs="?", default=DEFAULT_TRANSCRIPT)
    parser.add_argument("--calls", type=int, default=10)
    parser.add_argument("--question", choices=QUESTION_CHOICES, default="both")
    parser.add_argument(
        "--provider", choices=PROVIDER_CHOICES, default=None,
        help="classifier provider (default: auto by env presence)",
    )
    args = parser.parse_args(argv)

    provider = _select_provider(args.provider)
    if provider is None:
        _print_instructions()
        return 2

    key_env = GROQ_API_KEY if provider == "groq" else TYPESAFE_API_KEY
    if not os.getenv(key_env):
        # An explicitly requested leg with no key prints instructions and
        # exits — it never reports a 10/10-degraded run as if it measured.
        print(f"{key_env} is not set — the probe cannot run the {provider} leg.")
        return 2

    client: JevClassifierClient | GroqClassifierClient
    if provider == "groq":
        client = GroqClassifierClient()
        leg_note = (
            "the free Groq fallback (ticket 23): its confidence is "
            "uncalibrated at best (a generated self-report, advisory only) "
            "and this measured p50/p99 is the first real latency number for "
            "this leg"
        )
    else:
        client = JevClassifierClient()
        leg_note = "the Jev primary: calibrated choice confidence per answer"
    print(f"provider: {provider} ({leg_note})")
    print(f"endpoint: {client.url}")
    print(f"model   : {client.model}")
    print(f"question: {args.question} ({args.calls} calls)")
    print(f"input   : {args.transcript!r}")
    print("-" * 60)

    latencies: list[float] = []
    degraded = 0
    last_answers: dict = {}
    for _ in range(max(1, args.calls)):
        latency_ms, answers = _run_once(client, args.transcript, args.question)
        latencies.append(latency_ms)
        last_answers = answers
        if not answers:
            degraded += 1

    latencies.sort()
    p50 = _percentile(latencies, 0.50)
    p99 = _percentile(latencies, 0.99)
    print(f"p50    : {p50:.1f} ms   (target <100ms typical-case)")
    print(f"p99    : {p99:.1f} ms")
    print(f"min/max: {latencies[0]:.1f} / {latencies[-1]:.1f} ms")
    print(f"degraded calls: {degraded}/{len(latencies)} (see client log for reasons)")
    print("\nlast answers:")
    for key, answer in last_answers.items():
        if isinstance(answer, dict):
            choice = answer.get("choice")
            noul = answer.get("noul")
            confidence = answer.get("confidence")
            value = choice if choice is not None else noul
            print(f"  {key}: {value!r} (confidence={confidence!r})")
        else:
            print(f"  {key}: degraded — no answer")

    print(
        "\nNote: p50/p99 above are measured against the live endpoint with this\n"
        "machine's network path; they are the numbers that gate threshold\n"
        "tuning (ADR-0007). Until they exist, treat the <100ms target as\n"
        "unverified."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
