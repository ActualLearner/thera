# 19: Real voice + first-run runbook

**Status:** merged — PR #15 squash-merged to `main` as `c84fdb3` (2026-10-26); review GO, zero HIGHs. Manual-acceptance tail (runbook run) still pending with the user.
**Blocked by:** 18
**Source:** user goal 2026-10-25 — same as ticket 18, plus voice; the runbook is the manual-acceptance tail.

## What to build

**Voice capture front-end** (the ticket-09 "next piece"): mic PCM → `SpeechChunk(speech=bool)` flags → ticket-09's `EndpointingController` → transcript → the pipeline voice path, wired into the real composition from ticket 18.

- Pick the leanest honest dependency stack per B8 (e.g. `sounddevice` for capture + `webrtcvad` for flags, behind an `audio` optional-dependency extra). These are declared, never hand-rolled where the DSP is non-trivial.
- No mic / no device / permission denied → **labelled degradation to the typed path** (one honest log line + HUD state, not a crash) — the app remains runnable voice-less.
- The endpointing/barge-in latency numbers stay "design targets, not measured" (A5) until you measure them with real keys.
- Streaming Parakeet partials remain out of scope (b HTTP-polling transcript only) — this ticket's barge-in is transcript-level, as shipped in ticket 10.

**First-run runbook** (`docs/runbook-first-run.md`) — the manual steps you do once, then the try-it-out checklist:

1. Prerequisites: Rust stable + Node 22+, Python 3.11+, `python -m venv backend/.venv && pip install -e 'backend[dev,audio]'`, `npm install`.
2. Keys you provide manually in `.env` / settings: `TYPESAFE_API_KEY` (classifier; waitlist fallback: leave absent → degraded-agrees-with-floor path, the runbook says exactly what degraded feels like), `NEBIUS_API_KEY` (Tier-1/2 real legs).
3. Launch: `npm run tauri dev` (or the built binary once it exists).
4. First-run checklist, each step one line of expected result: type a goal → watch grounding resolve + action execute → check the chat log shows transcript/plan/verdict → queue a second goal mid-sequence → watch auto-drain → barge-in "stop" and "actually open <x> instead" → confirm the abort/steer behavior per tickets 10/11 → speak a goal with the mic → confirm endpointing decides turn end → toggle vision off and hit a canvas app → confirm the exact honest message → corrupt `~/.thera/settings.json` → confirm labelled degrade + rescan.
5. Each manual line gets a filled-in result column by YOU — that's the ticket's human acceptance.

## Acceptance criteria

- [x] Capture seam injectable; hermetic tests drive fake PCM frames through the real endpointing → pipeline path (no real audio device in tests, A2). — 29 tests in `backend/tests/test_capture.py` (+3 in the exhaustiveness/settings/deferred-guards): fake 16 kHz mono PCM frames through the real `EndpointingController` → `Pipeline.voice_turn`, source-failure → `SOURCE_FAILED` pinned, B3 unions closed via `get_type_hints` dispatch checks, `classify_capture_failure` tested with synthetic messages, a real `webrtcvad` flags test (importorskip) and a live-device test env-gated to real hardware. Controls all injectable (`ProviderSeams.stt/frame_reader/speech_flags/spawn_thread`).
- [x] Real-device capture implemented behind the injectable seam; where it can't be verified headlessly, the ticket file says so — no fake passes. — `SoundDeviceFrameReader` (lazy stream open, retire-on-failure) + `WebRtcVadFlags` in `backend/thera/audio/capture.py`; sounddevice verified importable in the venv but **no real microphone end-to-end run happened on this machine** (PortAudio native lib absent — its open-failure path is exercised env-gated). Live-only pending for a desktop session with a mic + `libportaudio2`: real speech onset → real endpoint, and the real wording of the `device-busy`/`permission-denied` messages (labels are message-classified per B3 from synthetic text).
- [x] Runbook exists and each manual step is reproducible against the landed code; the degraded-no-key path is drafted explicitly. — `docs/runbook-first-run.md`: prerequisites, env keys (`TYPESAFE_API_KEY`/`NEBIUS_API_KEY` — no `.env` auto-loader, exported env only), launch (`PORT=5173 npm run serve` + `npm run tauri dev`, headless sidecar alternative), 9-step checklist with expected-result wording captured **code-verified headlessly** (boot transcript, corrupt-settings line, no-key invoke → STOPPED frames reproduced during this ticket) and every desktop/mic step labelled live-only. Latency numbers stay design targets (A5).
- [x] Backend suite green with the new extra declared; contracts 0 lines. — pytest **972 passed** (937 baseline + 35 new); mypy **Success, 79 source files**; node **55 pass**; `git diff integration/runnable-app -- backend/thera/contracts.py` = **0 lines**. `[audio]` extra declared in `backend/pyproject.toml` (`sounddevice`, `webrtcvad-wheels`; upstream `webrtcvad` is sdist-only C build — wheels extra keeps B8 lean + installable).
- [ ] HITL tail: user runs the checklist and reports back — this is the milestone's "I ran and tried it" gate. — **Unticked pending the user run of `docs/runbook-first-run.md` §4** (needs a desktop with mic + free X11 seat + sponsor keys).

## Blocked by

- 18 ( Tickets 18's boot function is the harness this captures into).
