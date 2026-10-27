#!/usr/bin/env python3
"""Streaming STT probe — one real mic turn through the live Deepgram stream.

Ticket 22 item 5: the same capture path as production (ticket 19 —
`sounddevice` frames → WebRTC VAD → endpointed `MicAudioSource`) feeds the
*real* selected STT transport (`StreamingSTT.from_env`, Deepgram when
`DEEPGRAM_API_KEY` is set) and prints every event honestly:

    [stt-probe] partial 142ms "open"
    [stt-probe] final 612ms "open youtube"

HONESTY: this probe never fabricates a transcript. No key → print the
signup instructions (keyless exit 0, not a crash); capture/transport
failures degrade with labelled lines; a stream with no committed final is
reported as exactly that.

Usage
-----
    cd backend
    DEEPGRAM_API_KEY=... .venv/bin/python scripts/stt_probe.py --turns 1

Notes: requires the ``[audio]`` extra (mic capture) and a real input device —
this probe is deliberately NOT hermetic (it is the live leg). The hermetic
suite stays the gate for the transport logic.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Callable, Iterator

# Allow running from the repo without an editable install.
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from thera.audio.stt import DEEPGRAM_CONSOLE_URL  # noqa: E402
from thera.audio.stt import StreamingSTT, TranscriptEvent  # noqa: E402

ENV_API_KEY = "DEEPGRAM_API_KEY"


def _print_instructions() -> None:
    print(
        f"{ENV_API_KEY} is not set — the probe cannot open a Deepgram stream.\n"
        "\n"
        "To run the live probe:\n"
        "  1. create a Deepgram account (free, no credit card; the $200 "
        "credit does not expire):\n"
        f"     {DEEPGRAM_CONSOLE_URL}\n"
        f"  2. export {ENV_API_KEY}=<your-key>\n"
        "  3. re-run this script:\n"
        f"     {ENV_API_KEY}=... .venv/bin/python scripts/stt_probe.py\n"
        "\n"
        "Without a key, run the hermetic suite instead:\n"
        "  cd backend && .venv/bin/python -m pytest -q tests/test_stt.py"
    )


def _capture_turn() -> tuple[bytes, int | None]:
    """One real endpointed mic turn via the production capture path.

    Returns (audio, None) on a captured turn, or (b"", labelled reason) —
    device/import trouble announces its own line here. Never fabricates an
    utterance from silence or unclear frames (A3).
    """
    try:
        from thera.audio.capture import (  # noqa: PLC0415 — the audio extra
            MicAudioSource,
            SoundDeviceFrameReader,
            WebRtcVadFlags,
            classify_capture_failure,
        )

        reader = SoundDeviceFrameReader(log=lambda line: print(f"[stt-probe] {line}"))
        flags = WebRtcVadFlags()
    except Exception as exc:
        print(f"[stt-probe] degraded — capture setup failed: {type(exc).__name__}: {exc}")
        print(
            "[stt-probe] the mic capture path needs the [audio] extra: "
            "cd backend && pip install -e '.[audio]'"
        )
        return b"", "capture setup failed (extra missing or import error)"
    try:
        source = MicAudioSource(reader, flags)
        if not source.prime():
            if source.failure is not None:
                cause = classify_capture_failure(source.failure)
                print(
                    f"[stt-probe] degraded — device trouble "
                    f"({cause.value}): {source.failure}"
                )
                return b"", f"device trouble ({cause.value}): {source.failure}"
            print(
                "[stt-probe] honest empty: no speech onset within the "
                "utterance window — nothing dispatched"
            )
            return b"", "utterance window elapsed without speech onset"
    except Exception as exc:
        print(f"[stt-probe] degraded — capture failed: {exc}")
        return b"", f"capture failed: {exc}"
    return source.audio(), None


def _run_stream(stream_factory: Callable[[], Iterator[TranscriptEvent]]) -> int:
    """Yield the turn's events live, labelled with per-event latency."""
    committed = False
    stream_start = time.perf_counter()
    try:
        for event in stream_factory():
            ms = (time.perf_counter() - stream_start) * 1000.0
            label = "final" if event.final else "partial"
            print(f'[stt-probe] {label} {ms:.0f}ms "{event.text}"')
            committed = committed or event.final
    except Exception as exc:
        print(f"[stt-probe] degraded — the streaming turn failed: {exc}")
        return 1
    if not committed:
        print(
            "[stt-probe] honest empty: the stream yielded no committed final "
            "— no transcript is invented"
        )
        return 1
    print("[stt-probe] turn complete")
    return 0


def main(
    argv: list[str] | None = None,
    *,
    stream_factory: Callable[[], Iterator[TranscriptEvent]] | None = None,
) -> int:
    """The probe. `stream_factory` is the hermetic seam: tests inject canned
    events; production (None) wires the real selected transport per turn."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--turns", type=int, default=1)
    args = parser.parse_args(argv)

    if not os.getenv(ENV_API_KEY):
        _print_instructions()
        return 0

    stt = StreamingSTT.from_env()
    for turn in range(max(1, args.turns)):
        print(f"[stt-probe] turn {turn + 1}/{max(1, args.turns)} — speak now")
        if stream_factory is None:
            audio, reason = _capture_turn()
            if reason is not None:
                print(f"[stt-probe] honest empty: {reason}")
                return 1
            stream_factory = lambda audio=audio: stt.stream(audio)  # noqa: E731 — turn-local closure
        status = _run_stream(stream_factory)
        if status != 0:
            return status
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
