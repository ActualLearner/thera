"""StreamingSTT: narrow wrapper around NVIDIA Parakeet on Nebius.

The wire protocol for Parakeet streaming is not pinned down in-repo, so the
transport boundary is explicit: a session yields transcript events, and any
transport we have not implemented says so loudly rather than inventing an API.
"""

from __future__ import annotations

import pytest

from thera.audio.stt import (
    ParakeetConfig,
    STTNotConfiguredError,
    TranscriptEvent,
    StreamingSTT,
)
from thera.audio.stt import StubParakeetTransport


class FakeTransport:
    """Replays canned transcript events."""

    def __init__(self, events: list[TranscriptEvent], *, closes: bool = True) -> None:
        self.events = events
        self.started = False
        self.stopped = False
        self.closes = closes

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True

    def transcribe(self, audio: bytes):
        yield from self.events


def test_transcript_event_marks_finality():
    partial = TranscriptEvent(text="open", final=False)
    final = TranscriptEvent(text="open youtube", final=True)

    assert partial.final is False
    assert final.final is True


def test_stream_yields_events_from_transport():
    events = [
        TranscriptEvent(text="open", final=False),
        TranscriptEvent(text="open youtube", final=True),
    ]
    stt = StreamingSTT(transport=FakeTransport(events))

    assert list(stt.stream(b"pcm-bytes")) == events


def test_final_transcript_is_the_last_final_event():
    events = [
        TranscriptEvent(text="open", final=False),
        TranscriptEvent(text="open youtube", final=True),
    ]
    stt = StreamingSTT(transport=FakeTransport(events))

    assert stt.transcribe(b"pcm-bytes") == "open youtube"


def test_config_defaults_come_from_env(monkeypatch):
    monkeypatch.setenv("NEBIUS_API_KEY", "secret")
    monkeypatch.setenv("NEBIUS_BASE_URL", "https://api.example.test/v1")

    config = ParakeetConfig.from_env()

    assert config.api_key == "secret"
    assert config.base_url == "https://api.example.test/v1"


def test_stub_transport_raises_not_implemented_with_guidance():
    transport = StubParakeetTransport(ParakeetConfig(api_key="k", base_url="https://x/v1"))

    with pytest.raises(NotImplementedError) as excinfo:
        list(transport.transcribe(b"pcm"))

    message = str(excinfo.value)
    assert "parakeet" in message.lower()
    assert "nebius" in message.lower()


def test_from_env_without_key_yields_unconfigured_config(monkeypatch):
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)

    config = ParakeetConfig.from_env()

    assert config.api_key == ""
    with pytest.raises(STTNotConfiguredError):
        StreamingSTT.from_env().transcribe(b"pcm")
