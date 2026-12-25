"""StreamingSTT: the frozen STTTransport seam.

A session yields transcript events, and any transport we have not implemented
says so loudly rather than inventing an API. Ticket 22 adds the first real
transport (Deepgram streaming WebSocket) behind the same seam; the
Parakeet-via-Nebius transport stays an honest stub until its key+protocol
land.
"""

from __future__ import annotations

import pytest

from thera.audio.stt import (
    DeepgramConfig,
    DeepgramSTTError,
    DeepgramStreamingTransport,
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


def test_final_transcript_is_committed_not_the_last_partial():
    events = [
        TranscriptEvent(text="open", final=False),
        TranscriptEvent(text="open youtube", final=True),
    ]
    stt = StreamingSTT(transport=FakeTransport(events))

    assert stt.transcribe(b"pcm-bytes") == "open youtube"


def test_final_transcript_joins_every_final_in_wire_order():
    """Two utterances inside one turn window BOTH survive (no last-final
    overwrite): the committed transcript is the finals joined in order."""
    events = [
        TranscriptEvent(text="open", final=False),
        TranscriptEvent(text="open youtube", final=True),
        TranscriptEvent(text="and search my tickets", final=True),
    ]
    stt = StreamingSTT(transport=FakeTransport(events))

    assert stt.transcribe(b"pcm-bytes") == "open youtube and search my tickets"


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
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    config = ParakeetConfig.from_env()

    assert config.api_key == ""
    with pytest.raises(STTNotConfiguredError):
        StreamingSTT.from_env().transcribe(b"pcm")


# ---------------------------------------------------------------------------
# Ticket 22: the Deepgram streaming transport (selection order first — TDD)
# ---------------------------------------------------------------------------


class FakeDeepgramSocket:
    """A WebSocket-shaped fake: canned server frames FIFO, sends recorded."""

    def __init__(self, replies: list[str]) -> None:
        self.replies = list(replies)
        self.sent: list[str | bytes] = []
        self.closed = False
        self.url: str | None = None
        self.headers: list[str] | None = None

    def send(self, data: str | bytes) -> None:
        self.sent.append(data)

    def recv(self) -> str:
        if not self.replies:
            return '{"type": "CloseStream"}'
        return self.replies.pop(0)

    def close(self) -> None:
        self.closed = True


def _deepgram_transport(
    socket: FakeDeepgramSocket,
    *,
    model: str | None = None,
    base_url: str | None = None,
) -> DeepgramStreamingTransport:
    config = DeepgramConfig(
        api_key="dg-test-key",
        model="nova-3" if model is None else model,
        base_url="wss://api.deepgram.com/v1/listen" if base_url is None else base_url,
    )

    def connect(url: str, headers: list[str]) -> FakeDeepgramSocket:
        socket.url = url
        socket.headers = headers
        return socket

    return DeepgramStreamingTransport(config, connect=connect)


def test_from_env_with_deepgram_key_selects_deepgram_first(monkeypatch):
    """Selection order: DEEPGRAM_API_KEY wins before the Parakeet stub."""
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")

    stt = StreamingSTT.from_env()

    assert stt.provider_name == "deepgram-streaming"
    assert isinstance(stt.config, DeepgramConfig)
    assert stt.config.api_key == "dg-key"


def test_from_env_nebius_only_still_gets_the_honest_stub(monkeypatch):
    """A Nebius-only setup keeps today's stub — no invented Nebius streaming."""
    monkeypatch.setenv("NEBIUS_API_KEY", "neb-key")
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    stt = StreamingSTT.from_env()

    assert stt.provider_name == "parakeet-stub"


def test_from_env_explicit_key_overrides_the_environment(monkeypatch):
    """Ticket 27: a resolved key value (including "") overrides the env.

    `None` keeps the today-shape env selection; the resolved value from the
    BYOK key store is passed straight through by boot.
    """
    monkeypatch.setenv("DEEPGRAM_API_KEY", "env-key")
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)

    from thera.audio.stt import DeepgramStreamingTransport

    stt = StreamingSTT.from_env(api_key="stored-key")
    assert stt.provider_name == "deepgram-streaming"
    assert isinstance(stt.config, DeepgramConfig)
    assert stt.config.api_key == "stored-key"

    pinned_off = StreamingSTT.from_env(api_key="")
    assert pinned_off.provider_name == "parakeet-stub"


def test_config_defaults_come_from_env_deepgram(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_STT_URL", raising=False)
    monkeypatch.delenv("DEEPGRAM_STT_MODEL", raising=False)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "secret")

    config = DeepgramConfig.from_env()

    assert config.api_key == "secret"
    assert config.base_url == "wss://api.deepgram.com/v1/listen"
    assert config.model == "nova-3"
    assert config.sample_rate == 16000  # the capture path's rate (ticket 19)


def test_deepgram_stream_maps_partials_then_final():
    """Wire mapping, pinned events: interim → final=False, is_final → True.

    Independently derived (A7): the transcript/is_final pairs are read off
    the pinned Deepgram Results frames below, not "because the code maps it".
    """
    socket = FakeDeepgramSocket(
        [
            '{"type": "Metadata", "request_id": "r1"}',
            '{"type": "Results", "is_final": false, "channel": '
            '{"alternatives": [{"transcript": "open", "confidence": 0.9}]}}',
            '{"type": "Results", "is_final": true, "channel": '
            '{"alternatives": [{"transcript": "open youtube", "confidence": 0.93}]}}',
        ]
    )
    transport = _deepgram_transport(socket)

    events = list(transport.transcribe(b"pcm-bytes"))

    assert events == [
        TranscriptEvent(text="open", final=False),
        TranscriptEvent(text="open youtube", final=True),
    ]
    # The turn's audio went out raw first, then one flush frame:
    assert socket.sent == [b"pcm-bytes", '{"type": "CloseStream"}']
    assert socket.closed is True


def test_deepgram_empty_and_undecodable_alternatives_claim_nothing():
    """No fabricated events: empty transcripts and empty alternatives are
    skipped, exactly like an unclear frame (A3)."""
    socket = FakeDeepgramSocket(
        [
            '{"type": "Results", "is_final": false, "channel": '
            '{"alternatives": [{"transcript": "", "confidence": 0.0}]}}',
            '{"type": "Results", "is_final": true, "channel": {"alternatives": []}}',
            '{"type": "Results", "is_final": true, "channel": '
            '{"alternatives": [{"transcript": "go now", "confidence": 0.8}]}}',
        ]
    )
    transport = _deepgram_transport(socket)

    assert list(transport.transcribe(b"pcm")) == [
        TranscriptEvent(text="go now", final=True)
    ]


def test_deepgram_undecodable_frame_degrades_labelled_never_fabricates():
    socket = FakeDeepgramSocket(["<html>proxy error</html>"])
    transport = _deepgram_transport(socket)

    with pytest.raises(DeepgramSTTError) as excinfo:
        list(transport.transcribe(b"pcm"))

    message = str(excinfo.value)
    assert "undecodable" in message.lower()
    assert "deepgram" in message.lower()
    assert socket.closed is True


def test_deepgram_error_frame_stops_the_turn_with_the_frame_text():
    """A vendor Error frame mid-stream is a labelled turn stop carrying the
    frame's own error text — never a silent skip: the turn ends honestly
    with the partials already yielded as all it claims."""
    socket = FakeDeepgramSocket(
        [
            '{"type": "Results", "is_final": true, "channel": '
            '{"alternatives": [{"transcript": "open", "confidence": 0.9}]}}',
            '{"type": "Error", "description": "transcription quota exceeded"}',
        ]
    )
    transport = _deepgram_transport(socket)

    with pytest.raises(DeepgramSTTError) as excinfo:
        list(transport.transcribe(b"pcm"))

    message = str(excinfo.value)
    assert "Error frame" in message
    assert "transcription quota exceeded" in message
    assert socket.closed is True


def test_deepgram_error_frame_text_is_read_from_the_message_field():
    """The vendor's second Error-frame spelling (`message`, not
    `description`) is read the same way."""
    socket = FakeDeepgramSocket(['{"type": "Error", "message": "bad audio frame"}'])
    transport = _deepgram_transport(socket)

    with pytest.raises(DeepgramSTTError) as excinfo:
        list(transport.transcribe(b"pcm"))

    assert "deepgram sent an Error frame: bad audio frame" in str(excinfo.value)


def test_deepgram_auth_rejection_is_labelled_not_a_crash():
    def rejecting_connect(url: str, headers: list[str]) -> FakeDeepgramSocket:
        raise RuntimeError("Handshake status 401")

    config = DeepgramConfig(api_key="wrong-key")
    transport = DeepgramStreamingTransport(config, connect=rejecting_connect)

    with pytest.raises(DeepgramSTTError) as excinfo:
        list(transport.transcribe(b"pcm"))

    message = str(excinfo.value)
    assert "401" in message
    assert "DEEPGRAM_API_KEY" in message


def test_deepgram_request_shape_url_and_auth_header():
    socket = FakeDeepgramSocket([])
    transport = _deepgram_transport(
        socket,
        model="nova-3",
        base_url="wss://api.deepgram.com/v1/listen",
    )

    list(transport.transcribe(b"pcm"))

    assert socket.url == (
        "wss://api.deepgram.com/v1/listen"
        "?model=nova-3"
        "&encoding=linear16&sample_rate=16000&channels=1"
        "&interim_results=true"
    )
    assert socket.headers == ["Authorization: Token dg-test-key"]


def test_deepgram_stream_url_query_override_keeps_a_user_model_standing():
    """A `DEEPGRAM_STT_URL` override that already carries its own query
    string: the pinned parameters append with `&` (no second `?`), and the
    user-supplied `model=` stands — no duplicate `model=` parameter."""
    socket = FakeDeepgramSocket([])
    transport = _deepgram_transport(
        socket,
        base_url="wss://api.deepgram.com/v1/listen?model=nova-2",
    )

    list(transport.transcribe(b"pcm"))

    assert socket.url == (
        "wss://api.deepgram.com/v1/listen?model=nova-2"
        "&encoding=linear16&sample_rate=16000&channels=1"
        "&interim_results=true"
    )
    assert socket.url.count("model=") == 1
    assert socket.headers == ["Authorization: Token dg-test-key"]


def test_streaming_stt_without_any_key_names_both_missing_legs(monkeypatch):
    """The honest stop reason names BOTH legs (ticket 22 item 3)."""
    monkeypatch.delenv("NEBIUS_API_KEY", raising=False)
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    with pytest.raises(STTNotConfiguredError) as excinfo:
        StreamingSTT.from_env().transcribe(b"pcm")

    message = str(excinfo.value)
    assert "DEEPGRAM_API_KEY" in message
    assert "NEBIUS_API_KEY" in message
