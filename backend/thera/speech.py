"""Speech to text: Deepgram when there is a key for it, otherwise Whisper on Groq.

If Deepgram fails and a Groq key is there, Whisper takes over, so a used-up credit does not
end voice control.
"""

import contextlib
import io
import wave
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx

from thera.errors import ProviderError
from thera.microphone import RATE
from thera.providers import provider_name, request

DEEPGRAM_URL = "https://api.deepgram.com/v1"
TIMEOUT_S = 15.0


@dataclass(frozen=True)
class SpeechSetup:
    deepgram_key: str
    deepgram_model: str
    planner_url: str
    planner_key: str
    whisper_model: str

    @property
    def can_use_whisper(self) -> bool:
        return bool(self.planner_key) and provider_name(self.planner_url) == "Groq"


class Transcriber:
    def __init__(self, setup: Callable[[], SpeechSetup], client: httpx.AsyncClient) -> None:
        self._setup = setup
        self._client = client

    @property
    def is_ready(self) -> bool:
        setup = self._setup()
        return bool(setup.deepgram_key) or setup.can_use_whisper

    async def warm_up(self) -> None:
        """Open a connection while the user is still speaking, for the recording to use.

        The handshakes take half a second or more on a distant server.
        """
        setup = self._setup()
        url = DEEPGRAM_URL if setup.deepgram_key else setup.planner_url
        with contextlib.suppress(httpx.HTTPError, httpx.InvalidURL):
            await self._client.get(url, timeout=TIMEOUT_S)

    async def transcribe(self, sound: bytes) -> str:
        """Turn 16 kHz mono 16-bit sound into text. Raises ProviderError."""
        setup, recording = self._setup(), _as_wav(sound)
        if setup.deepgram_key:
            try:
                return await self._deepgram(setup, recording)
            except ProviderError:
                if not setup.can_use_whisper:
                    raise
        if setup.can_use_whisper:
            return await self._whisper(setup, recording)
        raise ProviderError("missing_key", "Add a Groq or Deepgram key in Settings to use voice.")

    async def test_deepgram(self) -> None:
        """Raises ProviderError when the key does not work. Uses no credit."""
        key = self._setup().deepgram_key
        await request(
            self._client, "GET", f"{DEEPGRAM_URL}/projects", key=key, scheme="Token", timeout=10
        )

    async def _deepgram(self, setup: SpeechSetup, recording: bytes) -> str:
        answer = await request(
            self._client,
            "POST",
            f"{DEEPGRAM_URL}/listen",
            key=setup.deepgram_key,
            scheme="Token",
            params={"model": setup.deepgram_model, "smart_format": "true"},
            headers={"Content-Type": "audio/wav"},
            content=recording,
            timeout=TIMEOUT_S,
        )
        return _text(answer, "Deepgram", "results", "channels", 0, "alternatives", 0, "transcript")

    async def _whisper(self, setup: SpeechSetup, recording: bytes) -> str:
        answer = await request(
            self._client,
            "POST",
            f"{setup.planner_url.rstrip('/')}/audio/transcriptions",
            key=setup.planner_key,
            data={"model": setup.whisper_model, "response_format": "json", "language": "en"},
            files={"file": ("goal.wav", recording, "audio/wav")},
            timeout=TIMEOUT_S,
        )
        return _text(answer, "Groq", "text")


def _as_wav(sound: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes(sound)
    return buffer.getvalue()


def _text(answer: Any, name: str, *path: str | int) -> str:
    try:
        for part in path:
            answer = answer[part]
    except (KeyError, IndexError, TypeError):
        raise ProviderError("bad_answer", f"{name} sent no transcript.") from None
    return str(answer).strip()
