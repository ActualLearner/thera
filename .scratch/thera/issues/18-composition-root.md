# 18: Composition root — the real app boots and talks

**Status:** accepted for implementation
**Blocked by:** 00–17 (milestone-1 landed via PR #13); none outstanding
**Source:** user goal 2026-10-25: "at the end of finishing all issues, I can run and try out the application" — this is the ticket that makes that true (typing first).

## What to build

The **real** sidecar entry (the Python main `src-tauri` actually spawns; NOT `backend/scripts/fake_backend.py`) constructs the full composition from settings and runs the existing sidecar protocol. Every seam landed in milestone 1 finally has a production constructor:

- `SettingsStore` loads; unknown file → conservative defaults seeded on first save (ticket-08 semantics).
- Memory store + episodes db from settings paths; `memory_search` handed to `Tier1Planner` per the composition shape ticket-12 documented.
- Classifier client built from the configured provider/key; **no key in settings → the existing honest degraded client** (agrees-with-floor semantics), not a crash, not a fake.
- `Pipeline` composed with: `chat` (ChatLog → sidecar stdout chat events — the ticket-15 relay, wired the way `fake_backend.py` does it), `barge_in` (transcript-level seam; live audio taps are ticket 19), `deferred_queue` (its `enqueue` on the `Enqueue` barge-in arm; snapshot frames onto stdout; stdin `cancel_goal` / cancel-everything command loop feeding `handle_command`), and **the `AbortToken` wired to the real kill path**: `AbortToken(kill=LinuxController.kill_current_step())` at construction — the composition-root wiring every ticket listed as pending.
- Warm service + X11 pool: constructed ONLY behind settings flags (conservative default: off), so an incorrect machine never loses the spawn-fallback correctness shipped in ticket 16.
- Enforce the delta-review invariant: the barge-in controller's lock-hold now reaches the injected kill; make "no `_apply` callback re-enters the controller" an enforced seam (test in the real composition), not just a comment.

## Acceptance criteria

- [ ] A real boot function constructs all of the above from a settings path; hermetic test boots it with fake providers (no network, no process, no sleep).
- [ ] `backend/scripts/smoke_boot.py` (or equivalent): drives one scripted typed goal through the real protocol loop end-to-end in-process — transcript in → chat records + verdict out → second goal queued → drained after the sequence → output assertions.
- [ ] Queue snapshot frames land on stdout in the exact wire shape ticket-11's HUD panel consumes; a stdin `cancel` command cancels a queued goal.
- [ ] The no-key degraded classifier path boots and agrees-with-floor (honest note in logs, no fabricated confidence).
- [ ] Full suites green from this composition (no tests removed); contracts diff 0 lines.
- [ ] Honest caveats recorded: what still needs a live Tauri window/mic/desktop; nothing faked as running.

## Blocked by

- None (fix branch folded; integration/runnable-app is the base).
