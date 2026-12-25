"""From the microphone to words: recording one sentence, transcribing it, and the outcomes."""

import asyncio
import math
from array import array
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import httpx
import pytest

from tests.world import sound
from thera.errors import ProviderError
from thera.microphone import (
    FRAME_BYTES,
    FRAME_MS,
    LONGEST_MS,
    PATIENCE_MS,
    RATE,
    NothingHeard,
    frames,
    loudness,
    record_sentence,
    recorder,
)
from thera.protocol import Microphone
from thera.speech import SpeechSetup, Transcriber
from thera.voice import Voice

QUIET = bytes(FRAME_BYTES)


def vowel(milliseconds: int) -> list[bytes]:
    """A buzz with the formants of an "ah", which a speech detector takes for a voice."""
    formants = ((700, 1.0), (1200, 0.6), (2600, 0.3))
    pitch = 130
    harmonics = [
        (pitch * n, sum(gain / (1 + ((pitch * n - f) / 90) ** 2) for f, gain in formants))
        for n in range(1, 28)
    ]
    period = [
        sum(gain * math.sin(2 * math.pi * f * i / RATE) for f, gain in harmonics)
        for i in range(RATE // 10)  # every harmonic of 130 Hz fits 0.1 s
    ]
    peak = max(map(abs, period))
    tone = array("h", (round(12000 * sample / peak) for sample in period)).tobytes()
    data = tone * (milliseconds // 100 + 1)
    count = milliseconds // FRAME_MS
    return [data[i * FRAME_BYTES : (i + 1) * FRAME_BYTES] for i in range(count)]


def pause(milliseconds: int) -> list[bytes]:
    return [QUIET] * (milliseconds // FRAME_MS)


async def endless() -> AsyncIterator[bytes]:
    while True:
        yield QUIET


async def test_a_pause_ends_the_sentence() -> None:
    source = sound(*pause(1000), *vowel(900), *pause(300), *vowel(600), *pause(5000))
    recorded = await record_sentence(source, finish=asyncio.Event())
    left = [frame async for frame in source]
    seconds = len(recorded) / 2 / RATE
    assert 2.3 < seconds < 3.1  # a lead-in, both words with the gap, and the pause
    assert left  # it did not wait for the end


async def test_silence_is_given_up_on() -> None:
    with pytest.raises(NothingHeard):
        await record_sentence(endless(), finish=asyncio.Event())
    with pytest.raises(NothingHeard):
        await record_sentence(sound(*pause(PATIENCE_MS // 2)), finish=asyncio.Event())


async def test_a_long_speech_is_cut_off() -> None:
    recorded = await record_sentence(sound(*vowel(LONGEST_MS + 5000)), finish=asyncio.Event())
    assert len(recorded) <= LONGEST_MS // FRAME_MS * FRAME_BYTES


async def test_finishing_early_keeps_what_was_said() -> None:
    finish = asyncio.Event()

    async def speech() -> AsyncIterator[bytes]:
        for number, frame in enumerate(vowel(3000)):
            if number == 50:
                finish.set()
            yield frame

    recorded = await record_sentence(speech(), finish=finish)
    assert 45 <= len(recorded) // FRAME_BYTES <= 51


def test_loudness_runs_from_zero_to_one() -> None:
    assert loudness(QUIET) == 0
    assert 0.6 < loudness(vowel(20)[0]) <= 1


async def test_a_recorder_is_a_program_that_writes_sound() -> None:
    printf = ["head", "-c", str(FRAME_BYTES * 3 + 10), "/dev/zero"]
    assert [frame async for frame in frames(printf)] == [QUIET] * 3
    for broken in (["false"], ["/no/such/recorder"]):
        with pytest.raises(NothingHeard):
            [frame async for frame in frames(broken)]


def test_the_recorder_can_be_chosen(tmp_path: Path) -> None:
    assert recorder({"THERA_AUDIO_COMMAND": "cat 'a file'"}) == ["cat", "a file"]
    assert recorder({"PATH": str(tmp_path)}) is None


# -- speech to text -------------------------------------------------------------------------

DEEPGRAM_ANSWER = {"results": {"channels": [{"alternatives": [{"transcript": " Open Firefox. "}]}]}}


async def transcribe(answers: dict[str, httpx.Response], deepgram: str = "", groq: str = "") -> str:
    def answer(request: httpx.Request) -> httpx.Response:
        assert b"RIFF" in request.content
        return answers[request.url.host]

    setup = SpeechSetup(
        deepgram, "nova-3", "https://api.groq.com/openai/v1", groq, "whisper-large-v3-turbo"
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        transcriber = Transcriber(lambda: setup, client)
        assert transcriber.is_ready == bool(deepgram or groq)
        return await transcriber.transcribe(QUIET * 5)


async def test_the_connection_is_opened_ahead_without_the_key() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) > 1:
            raise httpx.ConnectError("offline")
        return httpx.Response(404)

    setup = SpeechSetup("secret", "nova-3", "https://api.groq.com/openai/v1", "also", "whisper")
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        transcriber = Transcriber(lambda: setup, client)
        await transcriber.warm_up()
        await transcriber.warm_up()  # being offline is for the real request to report
    assert [request.url.host for request in seen] == ["api.deepgram.com"] * 2
    assert "authorization" not in seen[0].headers


async def test_deepgram_goes_first() -> None:
    answers = {"api.deepgram.com": httpx.Response(200, json=DEEPGRAM_ANSWER)}
    assert await transcribe(answers, deepgram="d", groq="g") == "Open Firefox."


async def test_whisper_takes_over() -> None:
    answers = {
        "api.deepgram.com": httpx.Response(402, json={"err_msg": "no credit"}),
        "api.groq.com": httpx.Response(200, json={"text": " Open Firefox."}),
    }
    assert await transcribe(answers, groq="g") == "Open Firefox."
    assert await transcribe(answers, deepgram="d", groq="g") == "Open Firefox."
    with pytest.raises(ProviderError, match="credit on your Deepgram account"):
        await transcribe(answers, deepgram="d")


async def test_speech_problems_are_named() -> None:
    with pytest.raises(ProviderError, match="Add a Groq or Deepgram key"):
        await transcribe({})
    with pytest.raises(ProviderError, match="no transcript"):
        await transcribe({"api.deepgram.com": httpx.Response(200, json={})}, deepgram="d")


# -- both together --------------------------------------------------------------------------


class Session:
    def __init__(self, source: Callable[[], AsyncIterator[bytes]], text: str | Exception) -> None:
        self.events: list[Microphone] = []
        self.heard: list[str] = []
        self._text = text
        self.prepared = False
        self.voice = Voice(
            record=source,
            prepare=self._prepare,
            transcribe=self._transcribe,
            emit=self.events.append,
            heard=lambda text, _stopped: self.heard.append(text),
        )

    async def _prepare(self) -> None:
        self.prepared = True

    async def _transcribe(self, sound: bytes) -> str:
        assert self.prepared
        assert sound
        if isinstance(self._text, Exception):
            raise self._text
        return self._text

    async def end(self) -> Microphone:
        async with asyncio.timeout(5):
            while self.voice.is_listening:  # noqa: ASYNC110 - events are its only sign
                await asyncio.sleep(0)
        return self.events[-1]


async def test_what_was_said_is_handed_over() -> None:
    session = Session(lambda: sound(*vowel(800), *pause(1000)), "Open Firefox.")
    session.voice.listen()
    assert session.voice.is_listening
    assert (await session.end()).problem == ""
    assert session.heard == ["Open Firefox."]
    states = list(dict.fromkeys(event.state for event in session.events))
    assert states == ["listening", "transcribing", "off"]
    assert any(event.level > 0.5 for event in session.events)


@pytest.mark.parametrize(
    ("said", "text", "words"),
    [
        (pause(8000), "", "heard nothing"),
        (vowel(800), "", "could not make out"),
        (vowel(800), ProviderError("limited", "Groq's limit is reached."), "limit is reached"),
        (vowel(800), RuntimeError("bug"), "Something went wrong"),
    ],
)
async def test_every_outcome_is_explained(
    said: list[bytes], text: str | Exception, words: str
) -> None:
    session = Session(lambda: sound(*said), text)
    session.voice.listen()
    assert words in (await session.end()).problem
    assert session.heard == []


async def test_listening_can_be_cancelled_and_started_again() -> None:
    async def patient() -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0)
            yield QUIET

    session = Session(patient, "never")
    session.voice.cancel()
    session.voice.listen()
    await asyncio.sleep(0)
    session.voice.cancel()
    assert (await session.end()).problem == ""
    session.events.clear()
    session.voice.listen()
    await asyncio.sleep(0)
    session.voice.listen()  # finish now, with nothing said
    assert "heard nothing" in (await session.end()).problem
