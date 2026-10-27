"""stt_probe: the live STT probe's honest non-live paths (hermetic only).

The probe itself is deliberately NOT hermetic (real mic, real wire) — the
live leg is the user's post-key step (ticket 22 item 5). These tests pin the
paths that must hold without a key, a mic, or a network:

* keyless → compiled-in instructions naming the research-doc signup URL,
  exit 0 (not a crash);
* with a key and an injected event stream → labelled per-event lines and
  the committed final;
* an empty stream (no committed final) → the honest-empty line, exit 1.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Iterator

from thera.audio.stt import TranscriptEvent

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stt_probe.py"

_spec = importlib.util.spec_from_file_location("stt_probe", _SCRIPT)
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(probe)


def _canned(*events: TranscriptEvent) -> Iterator[TranscriptEvent]:
    yield from events


def test_keyless_run_prints_signup_url_and_exits_zero(capsys, monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)

    exit_code = probe.main(["--turns", "0"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "DEEPGRAM_API_KEY is not set" in output
    assert "https://console.deepgram.com" in output
    # The runbook's line: free, no card, credit does not expire.
    assert "no credit card" in output


def test_keyed_run_streams_labelled_events_and_exits_zero(capsys, monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")

    def factory() -> Iterator[TranscriptEvent]:
        yield TranscriptEvent(text="part", final=False)
        yield TranscriptEvent(text="partial plus final", final=True)

    exit_code = probe.main(["--turns", "1"], stream_factory=factory)

    output = capsys.readouterr().out
    assert exit_code == 0
    assert '[stt-probe] partial' in output and '"part"' in output
    assert '[stt-probe] final' in output and '"partial plus final"' in output
    assert "turn complete" in output


def test_stream_without_committed_final_is_honest_empty(capsys, monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")

    exit_code = probe.main(
        ["--turns", "1"],
        stream_factory=lambda: iter(
            [TranscriptEvent(text="unsure", final=False)]
        ),
    )

    output = capsys.readouterr().out
    assert exit_code == 1
    assert "no committed final" in output
    assert "no transcript is invented" in output


def test_degraded_turn_prints_the_labelled_cause_and_exits_one(capsys, monkeypatch):
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")

    def broken() -> Iterator[TranscriptEvent]:
        raise RuntimeError("auth rejected (Handshake status 401)")
        yield  # pragma: no cover — the label above is the point

    exit_code = probe.main(["--turns", "1"], stream_factory=broken)

    output = capsys.readouterr().out
    assert exit_code == 1
    assert "degraded — the streaming turn failed" in output
    assert "Handshake status 401" in output


# ---------------------------------------------------------------------------
# Multi-turn shape (`--turns 2` without the injected seam): one FRESH capture
# per turn — turn ≥2 must never re-transcribe turn-1 audio.
# ---------------------------------------------------------------------------


class _FakeRecordingSTT:
    """StreamingSTT stand-in: records the audio each stream actually got."""

    streamed: list[bytes] = []

    def stream(self, audio: bytes) -> Iterator[TranscriptEvent]:
        _FakeRecordingSTT.streamed.append(audio)
        yield TranscriptEvent(
            text=f"heard turn {len(_FakeRecordingSTT.streamed)}", final=True
        )


class _FakeRecordingSTTFactory:
    @classmethod
    def from_env(cls) -> "_FakeRecordingSTT":
        return _FakeRecordingSTT()


def test_multiturn_captures_fresh_audio_per_turn_and_streams_it_once(
    capsys, monkeypatch
):
    """`--turns 2` with the production path (no injected factory): the
    capture runs once per turn and each turn's stream consumes exactly that
    turn's fresh audio — turn 2 streams turn-2 audio, never turn-1's
    replay. Pins the turn ≥2 factory-reuse bug."""
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-key")

    captured: list[bytes] = []

    def fake_capture_turn() -> tuple[bytes, None, bool]:
        chunk = b"turn-" + str(len(captured) + 1).encode()
        captured.append(chunk)
        return chunk, None, False

    monkeypatch.setattr(probe, "_capture_turn", fake_capture_turn)
    monkeypatch.setattr(probe, "StreamingSTT", _FakeRecordingSTTFactory)

    exit_code = probe.main(["--turns", "2"])

    output = capsys.readouterr().out
    assert exit_code == 0
    # One capture per turn, one stream per turn, pairwise the same audio:
    assert captured == [b"turn-1", b"turn-2"]
    assert _FakeRecordingSTT.streamed == captured
    assert "turn 1/2" in output and "turn 2/2" in output
    assert 'heard turn 1' in output and 'heard turn 2' in output
