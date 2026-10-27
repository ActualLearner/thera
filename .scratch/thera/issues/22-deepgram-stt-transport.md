# 22: Real streaming STT — Deepgram transport behind the frozen `STTTransport` seam

**Status:** merged — milestone-2 PR #18 squash-merged to `main` as `07dffb6` (2026-10-27); reviews: per-ticket GO-after-fixes (10 folds) + final whole-tree GO (+3 doc-polish folds). Live mic leg pending the user's `DEEPGRAM_API_KEY`.
**Blocked by:** none (transport is testable hermetically; live leg gated on user's `DEEPGRAM_API_KEY`)
**Source:** user directive 2026-10-26 ("work on the voice" now, no Nebius key yet) + `docs/research/free-provider-options-2026-10-26.md` Q2 (winner: Deepgram streaming WebSocket — $200 free credit, no card, credits never expire, real streaming with partials; runner-up Gemini Live).

## What to build

1. **`DeepgramStreamingTransport` in `backend/thera/audio/` implementing the existing `STTTransport` Protocol** (`transcribe(audio) -> Iterable[TranscriptEvent]`, `backend/thera/audio/stt.py` — the seam is frozen-adjacent but NOT part of `contracts.py`; additive only, zero contracts diff). Map Deepgram streaming WS messages onto `TranscriptEvent(final=…)` honestly: partials → `final=False`, committed transcript → `final=True`. Decode WAV/PCM audio bytes exactly as the capture path produces them (follow ticket 19's `backend/thera/audio/capture.py` output framing).
2. **Config/env**: new frozen-style dataclass (mirroring `ParakeetConfig` conventions): `DEEPGRAM_API_KEY` env, `DEEPGRAM_STT_MODEL` override (default the model the research doc pins), no `.env` loader (env-only, per ADR/runbook). `StreamingSTT.from_env` selection order: `DEEPGRAM_API_KEY` → Deepgram; else current stub-by-default behavior is UNCHANGED (Nebius-only setups keep today's honest stub — do not invent Nebius streaming).
3. **Plumb into `composition.py`**: when `voice_capture` is on AND `DEEPGRAM_API_KEY` is set → use the real transport; when the flag is on but no STT key → the turn honestly ends `stopped` with a one-line named reason (upgrade the current Parakeet-stub message to name BOTH missing legs: STT key absent). Boot note line naming the selected STT provider (facade pattern of the existing `_stderr` notes).
4. **Hermetic tests** (`backend/tests/`): fake WebSocket-shaped transport fakes per the existing fakes conventions (`tests/composition_fakes.py`); partial→final mapping, error paths (auth failure → labelled degrade not crash), selection order, no-key honest stop. Proven red where applicable before implementation (the selection order test at least).
5. **Live probe script**: `backend/scripts/stt_probe.py` — mic (same capture path) → real Deepgram stream → prints partials/finals lines with per-event latency (`[stt-probe] partial 142ms "…"` style, honest on failure/absent key; friendly error text when the key env is missing: print the Deepgram console URL from the research doc). Keyless = compiled-in instructions + exit 0, not crash.
6. **Runbook + CONTEXT.md**: runbook §5/§2 gains the `DEEPGRAM_API_KEY` row (feeds: real streaming STT; absent → the labelled stop above). CONTEXT.md glossary "Parakeet" row: append an addendum-style note (like the B8 addendum pattern near the Notes section): the shipped transport is Deepgram streaming (research doc x-ref); Parakeet-via-Nebius remains design intent for when the key arrives — wording must not claim stickers it doesn't earn.

## Acceptance criteria

- Full gates green: pytest (worktree suite + new tests), mypy clean, node untouched 55 pass, `git diff main -- backend/thera/contracts.py` = 0 lines, backend-only scope in diff (no Rust/HUD files; `backend/thera/audio/`, `backend/thera/composition.py`, tests, scripts, docs).
- No invented transcripts anywhere: every failure is a labelled line; the STT-less path still BEHAVES like today honestly.
- Zero new dependencies unless no stdlib/base library can do a Deepgram WS client — check `config.json`/`pyproject.toml` for existing `websocket-client>=1.7` (ticket 6) and REUSE it rather than adding `websockets`/`deepgram-sdk` (B8; if genuinely impossible, name the extra in the report).
- Out of scope: classifier work (ticket 23), HUD UI (ticket 21), Nebius Parakeet streaming.
