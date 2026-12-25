"""Streaming STT behind the frozen-adjacent `STTTransport` seam.

The seam is one method:

    transport.transcribe(audio) -> Iterable[TranscriptEvent]

The capture path (ticket 19) hands the transport the complete turn audio
(16 kHz mono 16-bit linear PCM, post-endpointing). `TranscriptEvent.final`
distinguishes partial hypotheses from the committed transcript, which the
endpointing logic (VAD floor + classifier accelerator) consumes.

Two transports live here:

* `DeepgramStreamingTransport` — the *shipped* streaming transport
  (ticket 22; selected by the research doc
  `docs/research/free-provider-options-2026-10-26.md` Q2 winner: Deepgram
  streaming WebSocket, free credit, no card). Selected by
  `StreamingSTT.from_env` whenever `DEEPGRAM_API_KEY` is set. Its protocol
  is vendor-pinned, not invented: WS to `wss://api.deepgram.com/v1/listen`,
  raw linear16 audio bytes + one `CloseStream` flush out; `Metadata` /
  `Results` / `CloseStream` JSON frames back.
* `StubParakeetTransport` — the Parakeet-via-Nebius path stays design
  intent (no key; streaming wire protocol unconfirmed in-repo) and says so
  loudly rather than inventing an endpoint. Selected in every other case,
  unchanged from before ticket 22.

"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from enum import Enum
from typing import Any, Callable, Iterable, Iterator, Protocol

import msgspec

DEFAULT_BASE_URL = "https://api.tokenfactory.nebius.com/v1"


class STTNotConfiguredError(RuntimeError):
    """Raised when STT is asked to run without any STT leg's key.

    No ``DEEPGRAM_API_KEY`` (the shipped streaming transport) and no
    ``NEBIUS_API_KEY`` (Parakeet, design intent) — the reason names both.
    """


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


# ---------------------------------------------------------------------------
# Deepgram streaming transport (ticket 22)
# ---------------------------------------------------------------------------


class DeepgramSTTError(RuntimeError):
    """A Deepgram streaming-turn failure, labelled with the named cause.

    The transport raises this instead of letting a raw socket or parse error
    escape; the pipeline boundary reports the message verbatim as the honest
    STOPPED turn detail. It never wraps fabricated transcripts — a turn that
    could not be transcribed has no transcript.
    """


#: The honest stop reason whenever no STT key exists at all (ticket 22
#: item 3): ONE line naming BOTH missing legs.
_STT_NOT_CONFIGURED = (
    "streaming STT unconfigured: neither DEEPGRAM_API_KEY (Deepgram streaming "
    "— the shipped transport; key from console.deepgram.com) nor NEBIUS_API_KEY "
    "(Parakeet via Nebius — design intent, transport still stub) is set; "
    "the audio was not transcribed"
)

#: Research-doc-pinned defaults (A5): the model ID and endpoint come from the
#: Q2 "wire today" line, not from us.
DEEPGRAM_DEFAULT_BASE_URL = "wss://api.deepgram.com/v1/listen"
DEEPGRAM_DEFAULT_MODEL = "nova-3"
DEEPGRAM_CONSOLE_URL = "https://console.deepgram.com"

#: Per-socket-operation timeout, handed straight to
#: `websocket.create_connection`: it bounds each operation — the handshake
#: and every send/recv — NOT the whole turn (there is no total turn budget;
#: a slow-drip server can recycle one turn's frames across that many
#: windows). **Design target, not measured** (A5): generous headroom over
#: the endpointing targets. The per-op bound is what prevents a frozen
#: voice thread — a single hung recv raises (→ labelled turn failure)
#: instead of blocking the app forever.
DEEPGRAM_RECV_TIMEOUT_S = 10.0

_FLUSH_FRAME = '{"type": "CloseStream"}'


@dataclass(frozen=True)
class DeepgramConfig:
    """Env-only config (no `.env` loader, same rule as every other key)."""

    api_key: str
    base_url: str = DEEPGRAM_DEFAULT_BASE_URL
    model: str = DEEPGRAM_DEFAULT_MODEL
    #: The ticket-19 capture framing: 16 kHz mono linear16.
    sample_rate: int = 16000
    channels: int = 1

    @classmethod
    def from_env(cls) -> "DeepgramConfig":
        return cls(
            api_key=os.getenv("DEEPGRAM_API_KEY", ""),
            base_url=os.getenv("DEEPGRAM_STT_URL", DEEPGRAM_DEFAULT_BASE_URL),
            model=os.getenv("DEEPGRAM_STT_MODEL", DEEPGRAM_DEFAULT_MODEL),
        )


class _StreamSocket(Protocol):
    """The one-socket surface `transcribe` touches (injectable, A2)."""

    def send(self, data: str | bytes) -> None: ...
    def recv(self) -> str: ...
    def close(self) -> None: ...


#: Builds the streaming socket for one turn. Raises on failure — the caller
#: classifies every failure into a labelled `DeepgramSTTError` (A3).
Connect = Callable[[str, list[str]], _StreamSocket]


class _FrameKind(str, Enum):
    """How one received server frame is consumed (tagged, B3)."""

    #: The server's `CloseStream` acknowledgement — the turn is complete.
    END = "end"
    #: A decodable frame with no transcript in it (`Metadata`, unknown-but-
    #: decodable vendor types). Claims nothing.
    SKIP = "skip"
    #: A `Results` frame with transcript content.
    EVENT = "event"


@dataclass(frozen=True)
class _ParsedFrame:
    kind: _FrameKind
    event: TranscriptEvent | None = None


class _ResultsAlternative(msgspec.Struct, frozen=True):
    transcript: str = ""
    confidence: float = 0.0


class _ResultsChannel(msgspec.Struct, frozen=True):
    alternatives: list[_ResultsAlternative] = msgspec.field(default_factory=list)


class _ServerMessage(msgspec.Struct, frozen=True):
    """The pinned vendor wire shape — the single parsing authority (B2).

    `description` / `message` carry an `Error` frame's text (vendor docs
    show both spellings); msgspec ignores every other vendor-added key.
    """

    type: str = ""
    is_final: bool = False
    channel: _ResultsChannel | None = None
    description: str = ""
    message: str = ""


def _parse_frame(raw: str) -> _ParsedFrame:
    """One server frame → how to consume it.

    Undecodable bytes degrade loudly (labelled `DeepgramSTTError`) — a stream
    whose frames are garbage is a dead transport, not silence to paper over.
    Decodable results with an empty transcript claim nothing (A3). A vendor
    `Error` frame is likewise a labelled turn failure carrying the frame's
    own error text — never a silent skip. `Warning` frames stay SKIP (no
    transcript, no turn-fatal claim).

    """
    try:
        message = msgspec.json.decode(raw, type=_ServerMessage)
    except (msgspec.ValidationError, msgspec.DecodeError) as exc:
        raise DeepgramSTTError(
            f"deepgram sent an undecodable message (not JSON-wire shaped): "
            f"{raw[:120]!r} ({exc})"
        ) from exc
    if message.type == "CloseStream":
        return _ParsedFrame(kind=_FrameKind.END)
    if message.type == "Error":
        detail = (
            message.description
            or message.message
            or f"(no error text in {raw[:120]!r})"
        )
        raise DeepgramSTTError(f"deepgram sent an Error frame: {detail}")
    if message.type != "Results":
        # `Metadata` heartbeats and vendor-added frame types: no transcript
        # here, and no reason to fail the turn over them.
        return _ParsedFrame(kind=_FrameKind.SKIP)
    channel = message.channel
    transcript = channel.alternatives[0].transcript if channel and channel.alternatives else ""
    if not transcript:
        return _ParsedFrame(kind=_FrameKind.SKIP)
    return _ParsedFrame(
        kind=_FrameKind.EVENT,
        event=TranscriptEvent(text=transcript, final=message.is_final),
    )


def connect_reason(exc: BaseException) -> str:
    """Classify a connection failure from its text — parse-time policy (A4).

    Auth rejections name the key env var they should check; a missing
    `websocket-client` package names the install step; everything else is
    reported verbatim. Pure: tested with synthetic messages.
    """
    if isinstance(exc, ImportError):
        return (
            "the `websocket-client` package is missing — install it with "
            "`pip install websocket-client`"
        )
    text = str(exc)
    if "401" in text or "403" in text:
        return f"auth rejected ({text}) — check DEEPGRAM_API_KEY"
    return text


class _ClientSocket:
    """The real websocket-client socket, adapted to `_StreamSocket`.

    `recv` returns `""` iff the server closed the connection; every other
    failure surfaces as an exception the transport classifies.
    """

    def __init__(self, socket: Any) -> None:
        self._socket: Any = socket

    def send(self, data: str | bytes) -> None:
        self._socket.send(data)

    def recv(self) -> str:
        import websocket  # noqa: PLC0415 — the websocket-client import

        try:
            raw = self._socket.recv()
        except websocket.WebSocketConnectionClosedException:
            return ""
        if raw is None:
            return ""
        if isinstance(raw, bytes):
            return raw.decode("utf-8", errors="replace")
        return raw

    def close(self) -> None:  # pragma: no cover - network path
        try:
            self._socket.close()
        except Exception:
            pass


def _real_connect(url: str, headers: list[str], *, timeout: float) -> _StreamSocket:
    """The production `Connect`: websocket-client, one socket per turn.

    Import is deferred (cdp.py's pattern) so the module imports without the
    package; connect failures propagate raw for `connect_reason` to label.
    """
    import websocket  # noqa: PLC0415 — the websocket-client import

    return _ClientSocket(websocket.create_connection(url, timeout=timeout, header=headers))


class DeepgramStreamingTransport:
    """The real streaming STT behind the `STTTransport` seam (ticket 22).

    One transcribe call is one Deepgram streaming turn: connect, send the
    whole post-endpointed turn audio (raw linear16 bytes, the capture
    framing), send one `CloseStream` flush, yield a `TranscriptEvent` per
    `Results` frame (interim → `final=False`, `is_final` → `final=True`), and
    close. Guarded by the selection order: this transport runs only when a
    `DEEPGRAM_API_KEY` exists.

    Every failure path is labelled through `DeepgramSTTError` (connect, auth,
    send/recv, undecodable frame); no failure invents a transcript.
    """

    def __init__(
        self,
        config: DeepgramConfig,
        *,
        connect: Connect | None = None,
        timeout_s: float = DEEPGRAM_RECV_TIMEOUT_S,
    ) -> None:
        self._config = config
        self._connect = connect
        self._timeout_s = timeout_s

    @property
    def stream_url(self) -> str:
        """The per-turn socket URL with the pinned query parameters.

        When `DEEPGRAM_STT_URL` already carries its own query string (the
        research doc's full-URL override), the parameters are `&`-joined and
        a user-supplied `model=` is left standing.
        """
        config = self._config
        joiner = "&" if "?" in config.base_url else "?"
        params = []
        if "model=" not in config.base_url:
            params.append(f"model={config.model}")
        params.append(
            f"encoding=linear16&sample_rate={config.sample_rate}"
            f"&channels={config.channels}"
        )
        params.append("interim_results=true")  # partials are the point (ticket 22)
        return config.base_url + joiner + "&".join(params)

    @property
    def _auth_headers(self) -> list[str]:
        return [f"Authorization: Token {self._config.api_key}"]

    def transcribe(self, audio: bytes) -> Iterator[TranscriptEvent]:
        if not self._config.api_key:
            raise STTNotConfiguredError(_STT_NOT_CONFIGURED)
        try:
            socket = self._open()
        except DeepgramSTTError:
            raise
        except Exception as exc:
            raise DeepgramSTTError(
                f"the Deepgram streaming connection failed: {connect_reason(exc)}"
            ) from exc
        try:
            yield from self._stream_turn(socket, audio)
        finally:
            socket.close()

    def _open(self) -> _StreamSocket:
        if self._connect is None:
            return _real_connect(
                self.stream_url, self._auth_headers, timeout=self._timeout_s
            )
        return self._connect(self.stream_url, self._auth_headers)

    def _stream_turn(
        self, socket: _StreamSocket, audio: bytes
    ) -> Iterator[TranscriptEvent]:
        try:
            socket.send(audio)
            socket.send(_FLUSH_FRAME)
            while True:
                raw = socket.recv()
                if not raw:
                    # Server closed before the ack: every frame it sent has
                    # been yielded already — an honest (possibly empty) end.
                    return
                parsed = _parse_frame(raw)
                if parsed.kind is _FrameKind.END:
                    return
                if parsed.event is not None:
                    yield parsed.event
        except DeepgramSTTError:
            raise
        except Exception as exc:
            raise DeepgramSTTError(
                f"deepgram streaming turn failed mid-stream: {exc}"
            ) from exc


class StreamingSTT:
    """Thin facade over an STTTransport.

    `transcribe(audio)` returns the committed transcript — every final of
    the turn, joined in wire order (a turn window can hold more than one
    utterance; keeping only the last final silently drops speech);
    `stream(audio)` yields every event for callers that want the wire's
    partials too.
    """

    def __init__(self, transport: STTTransport, config: ParakeetConfig | DeepgramConfig | None = None) -> None:
        self._transport = transport
        self.config = config

    @classmethod
    def from_env(cls, api_key: str | None = None) -> "StreamingSTT":
        """Selection order (ticket 22 item 2): a `DEEPGRAM_API_KEY` selects
        the real Deepgram streaming transport; every other env shape keeps
        today's behavior exactly — the honest Parakeet stub. A Nebius key
        alone does NOT invent a Nebius streaming endpoint.

        Ticket 27 adds the BYOK override: an explicit ``api_key`` (already
        resolved by the composition's key precedence) replaces the env value
        — including ``""``, which pins "no Deepgram key" and keeps the stub
        selected even on a machine that exports ``DEEPGRAM_API_KEY``. ``None``
        keeps the env-only behaviour unchanged."""
        deepgram = DeepgramConfig.from_env()
        if api_key is not None:
            deepgram = replace(deepgram, api_key=api_key)
        if deepgram.api_key:
            return cls(transport=DeepgramStreamingTransport(deepgram), config=deepgram)
        config = ParakeetConfig.from_env()
        return cls(transport=StubParakeetTransport(config), config=config)

    @property
    def provider_name(self) -> str:
        """Which transport is behind this session (the boot-note seam)."""
        if isinstance(self._transport, DeepgramStreamingTransport):
            return "deepgram-streaming"
        if isinstance(self._transport, StubParakeetTransport):
            return "parakeet-stub"
        return "injected"

    def stream(self, audio: bytes) -> Iterator[TranscriptEvent]:
        yield from self._transport.transcribe(audio)

    def transcribe(self, audio: bytes) -> str:
        """The committed transcript: the turn's finals joined in wire order.

        Two utterances inside one turn window are both real speech — keeping
        only the last final would silently drop the first one.
        """
        if self.config is not None and not self.config.api_key:
            raise STTNotConfiguredError(_STT_NOT_CONFIGURED)
        finals: list[str] = []
        for event in self.stream(audio):
            if event.final:
                finals.append(event.text)
        return " ".join(finals)
