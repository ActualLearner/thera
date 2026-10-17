"""Streaming STT wrapper around NVIDIA Parakeet on Nebius.

The exact Parakeet *streaming* wire protocol on Nebius Token Factory is not
pinned down in-repo and we have no credentials to probe it. Rather than invent
an endpoint, this module fixes a narrow interface:

    transport.transcribe(audio) -> Iterable[TranscriptEvent]

and ships a `StubParakeetTransport` whose `transcribe` raises
NotImplementedError with a clear message. Swapping in the real transport is a
one-class change once the protocol is confirmed; nothing downstream moves.

`TranscriptEvent.final` distinguishes partial hypotheses from the committed
transcript, which is what the endpointing logic (VAD floor + classifier
accelerator) will consume later.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterable, Iterator, Protocol

DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1"


class STTNotConfiguredError(RuntimeError):
    """Raised when STT is asked to run without a Nebius API key."""


@dataclass(frozen=True)
class TranscriptEvent:
    """One transcription chunk. `final` marks the committed transcript."""

    text: str
    final: bool


@dataclass(frozen=True)
class ParakeetConfig:
    api_key: str
    base_url: str = DEFAULT_BASE_URL
    model: str = "nvidia/parakeet"

    @classmethod
    def from_env(cls) -> "ParakeetConfig":
        return cls(
            api_key=os.getenv("NEBIUS_API_KEY", ""),
            base_url=os.getenv("NEBIUS_BASE_URL", DEFAULT_BASE_URL),
            model=os.getenv("NEBIUS_STT_MODEL", "nvidia/parakeet"),
        )


class STTTransport(Protocol):
    """Narrow seam. Implement this to plug in the real Parakeet stream."""

    def transcribe(self, audio: bytes) -> Iterable[TranscriptEvent]: ...


class StubParakeetTransport:
    """Placeholder transport: says exactly what is missing, invents nothing."""

    def __init__(self, config: ParakeetConfig) -> None:
        self.config = config

    def transcribe(self, audio: bytes) -> Iterator[TranscriptEvent]:
        raise NotImplementedError(
            "Parakeet streaming transport is not implemented: the Nebius "
            "Token Factory Parakeet streaming endpoint (transport, chunk "
            "framing, and auth handshake) is unconfirmed in-repo. Implement "
            "STTTransport against the documented Parakeet API and pass it to "
            "StreamingSTT(transport=...). No audio was processed."
        )
        yield  # pragma: no cover - makes this a generator for typing symmetry


class StreamingSTT:
    """Thin facade over an STTTransport.

    `transcribe(audio)` returns the committed transcript (last final event);
    `stream(audio)` yields every event for callers that want partials.
    """

    def __init__(self, transport: STTTransport, config: ParakeetConfig | None = None) -> None:
        self._transport = transport
        self.config = config

    @classmethod
    def from_env(cls) -> "StreamingSTT":
        config = ParakeetConfig.from_env()
        return cls(transport=StubParakeetTransport(config), config=config)

    def stream(self, audio: bytes) -> Iterator[TranscriptEvent]:
        yield from self._transport.transcribe(audio)

    def transcribe(self, audio: bytes) -> str:
        if self.config is not None and not self.config.api_key:
            raise STTNotConfiguredError(
                "NEBIUS_API_KEY is not set; cannot transcribe audio"
            )
        final_text = ""
        for event in self.stream(audio):
            if event.final:
                final_text = event.text
        return final_text
