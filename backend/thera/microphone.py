"""Recording one spoken sentence.

The sound comes from the system's own recorder (`parec`, else `arecord`), which follows the
input device chosen in the desktop's sound settings. The microphone is open only while
Thera shows that it is listening.
"""

import asyncio
import math
import os
import shlex
import shutil
from array import array
from collections.abc import AsyncIterator, Callable, Mapping
from typing import cast

import webrtcvad

from thera.errors import TheraError

RATE = 16_000
FRAME_MS = 20
FRAME_BYTES = RATE * 2 * FRAME_MS // 1000

#: How long a pause ends the sentence. Shorter cuts people off in the middle.
PAUSE_MS = 700
#: Give up when nobody speaks.
PATIENCE_MS = 7_000
LONGEST_MS = 30_000
_LEAD_IN_MS = 300
_SPEECH_MS = 100

_RECORDERS = (
    "parec --raw --format=s16le --rate=16000 --channels=1 --latency-msec=20 --client-name=Thera",
    "arecord --quiet --file-type=raw --format=S16_LE --rate=16000 --channels=1",
)


class NothingHeard(TheraError):
    """Listening ended without a sentence."""


def recorder(environment: Mapping[str, str] = os.environ) -> list[str] | None:
    """The command that writes 16 kHz mono 16-bit sound to stdout, if there is one."""
    chosen = environment.get("THERA_AUDIO_COMMAND")
    if chosen:
        return shlex.split(chosen)
    for command in _RECORDERS:
        argv = command.split()
        if shutil.which(argv[0], path=environment.get("PATH")):
            return argv
    return None


async def frames(argv: list[str]) -> AsyncIterator[bytes]:
    """Run the recorder and yield its sound in frames of 20 ms."""
    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        sound = cast(asyncio.StreamReader, process.stdout)
    except OSError:
        raise NothingHeard("The microphone could not be opened.") from None
    heard = False
    try:
        while True:
            try:
                yield await sound.readexactly(FRAME_BYTES)
                heard = True
            except asyncio.IncompleteReadError:
                break
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
    if not heard:
        raise NothingHeard("The microphone gave no sound. Check it in your sound settings.")


async def record_sentence(
    source: AsyncIterator[bytes],
    *,
    finish: asyncio.Event,
    on_level: Callable[[float], None] = lambda _level: None,
) -> bytes:
    """Collect sound until the speaker pauses, `finish` is set or the time is up.

    Raises NothingHeard when nobody spoke.
    """
    detector = webrtcvad.Vad(2)
    sound: list[bytes] = []
    voiced = silent = 0
    began: int | None = None
    async for frame in source:
        sound.append(frame)
        if len(sound) % 4 == 0:
            on_level(loudness(frame))
        if detector.is_speech(frame, RATE):
            voiced, silent = voiced + 1, 0
            if began is None and voiced * FRAME_MS >= _SPEECH_MS:
                began = len(sound) - voiced
        else:
            silent += 1
            if began is None:
                voiced = 0
        elapsed = len(sound) * FRAME_MS
        if began is not None and silent * FRAME_MS >= PAUSE_MS:
            break
        if finish.is_set() or elapsed >= LONGEST_MS or (began is None and elapsed >= PATIENCE_MS):
            break
    if began is None:
        raise NothingHeard("Thera heard nothing.")
    return b"".join(sound[max(0, began - _LEAD_IN_MS // FRAME_MS) :])


def loudness(frame: bytes) -> float:
    """From 0 (a quiet room) to 1 (loud speech close by)."""
    samples = array("h", frame)
    level = math.sqrt(sum(sample * sample for sample in samples) / len(samples)) / 32768
    decibels = 20 * math.log10(max(level, 1e-5))
    return round(min(1.0, max(0.0, (decibels + 55) / 40)), 2)
