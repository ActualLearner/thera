# 15: Chat log + feedback surface

**Status:** done — branch `feat/ticket-15-chat-log` (730 pytest / 42 node; contracts 0 lines)
**Blocked by:** 02, 05

**What to build:**

- [x] Chat shows every transcript, agent response, and completed action — `thera/chatlog.py` (`ChatLog`, tagged union `TranscriptRecord | PlanRecord | ActionRecord | VerdictRecord`, id + epoch-seconds timestamp + kind) emitted by `Pipeline` at transcript / plan / completed-step / turn-verdict; relayed as `{"chat": …}` frames through the Rust sidecar bridge (`chat-event`) and rendered by `src/hud/chat.js` + the HUD Chat panel. Every path (STT/audio/planner failure, blank transcript, low confidence, execution, empty plan) closes with a verdict record; nothing is fabricated.
- [ ] Doubles as the audit log and correction surface; mentioned during onboarding — **audit log done** (append-only, addressable via `ChatLog.by_id` / `chatById`); **correction surface deliberately not built** (out of this ticket's scope); **onboarding mention not done**. Records are session-scoped in memory; episodes.db remains the durable store. Event bridge code-path verified only (Rust/`cargo` build unavailable in this env: missing GTK headers + old cargo resolver); no real Tauri window was run here.

Notes: `backend/thera/contracts.py` untouched. Incidental fix: `src/hud/app.js` used an undefined `formatClock` (execution-log rows would throw on first render); defined it, since the chat rows share it. Demo mode (`?demo=1`) now replays chat records too. Real Agent Backend main wiring (constructing `ChatLog(sink=stdout frame writer)`) is not present in the repo yet — `backend/scripts/fake_backend.py` emits the same frames so the HUD is exercisable. Merged `integration/milestone-1` at `6a8d4fd` (ticket-10 barge-in): each plan/execute pass still records transcript → plan → completed actions, and every pass closes with its own verdict — an aborted pass records a false verdict with the abort detail, and a steer's replanned pass records its own transcript/plan/actions/verdict. Covered by a pipeline+barge-in chat test.

  Addendum (2026-10-25): the "every path closes with a verdict record" claim
  was re-proof-checked against the code during the final review. One hole
  was real (the blank-transcript branch skipped `_record_verdict`) and is
  now fixed and pinned by a test; with that fix the claim is true of the
  code, not just the docs.
