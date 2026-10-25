# 19: Real voice + first-run runbook

**Status:** accepted for implementation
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

- [ ] Capture seam injectable; hermetic tests drive fake PCM frames through the real endpointing → pipeline path (no real audio device in tests, A2).
- [ ] Real-device capture implemented behind the injectable seam; where it can't be verified headlessly, the ticket file says so — no fake passes.
- [ ] Runbook exists and each manual step is reproducible against the landed code; the degraded-no-key path is drafted explicitly.
- [ ] Backend suite green with the new extra declared; contracts 0 lines.
- [ ] HITL tail: user runs the checklist and reports back — this is the milestone's "I ran and tried it" gate.

## Blocked by

- 18 ( Tickets 18's boot function is the harness this captures into).
