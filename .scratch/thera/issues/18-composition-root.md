# 18: Composition root — the real app boots and talks

**Status:** implemented on `feat/ticket-18-composition-root` (base `integration/runnable-app`; not merged/pushed)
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

- [x] A real boot function constructs all of the above from a settings path; hermetic test boots it with fake providers (no network, no process, no sleep). — `thera.composition.boot(settings_path)`; `backend/tests/test_composition.py` boots the real composition with only the machine-external seams faked (canned provider HTTP, gated runner, canned profile scan; counted `Event`s, zero sleeps). 12 composition tests, 0.42s.
- [x] `backend/scripts/smoke_boot.py` (or equivalent): drives one scripted typed goal through the real protocol loop end-to-end in-process — transcript in → chat records + verdict out → second goal queued → drained after the sequence → output assertions. — Runs the same `boot` the real entry uses, asserts on the real stdout frames (chat transcript/plan/action/verdict, queue snapshot filled→drained, HudEvent stream). Verified locally: exit 0.
- [x] Queue snapshot frames land on stdout in the exact wire shape ticket-11's HUD panel consumes; a stdin `cancel` command cancels a queued goal. — `{"queue":[{"id","goal"}]}` (exact two-key shape asserted); `-composition` test drives mid-flight enqueue ×2 → stdin `{"type":"cancel_goal","goal_id":"g1"}` → snapshot shows only the survivor → drain runs only it.
- [x] The no-key degraded classifier path boots and agrees-with-floor (honest note in logs, no fabricated confidence). — `classifier_api_key=""` boots; every interrupt decision is a labelled `Ignore` with `degraded=True` naming the missing key, `is_complete` defers to the VAD floor, zero HTTP calls (the client refuses to dial without a key).
- [x] Full suites green from this composition (no tests removed); contracts diff 0 lines. — pytest **937 passed** (919 baseline + 18 new: 12 composition + barge-in/settings from the two precursor commits), node **55 pass**, mypy **Success: no issues found in 77 source files**, `git diff integration/runnable-app -- backend/thera/contracts.py` = 0 lines. `git merge integration/runnable-app` → already up to date (no-op).
- [x] Honest caveats recorded: what still needs a live Tauri window/mic/desktop; nothing faked as running. — See below.

## Implementation note (honest pending, nothing faked as running)

- **Runtime goal entry**: stdin carries the existing shell protocol only (HUD `cancel_goal`); typed-goal *entry at runtime* waits for ticket-19's audio capture to call `CompositionApp.invoke`. To be runnable today, the real entry honors `--goal TEXT` (dev affordance, run once at boot), and the scripted-path proof is `smoke_boot.py` in-process. No shell/Rust code was changed (`src-tauri/src/` diff vs base = 0 lines) — only the dev placeholder `src-tauri/binaries/thera-backend-*` (shell script, the actual spawn path) now execs the real entry first, keeping the ticket-02 fake backend as a fallback.
- **Grounding resolver**: deliberately NOT composed at boot — its real constructor performs on-demand desktop/Chrome probes, which belong to a dispatched `gui_click`; `LinuxController` keeps its honest `no_grounding` fallback (a resolver can be injected per-seam).
- **Vision Gate / Tier-2 escalation loop**: milestone-2, unchanged.
- **Still needing a live Tauri window/mic/desktop**: HUD rendering of the frames, real X11 interactions, CDP warm, real WM snapshot, real mic/audio (ticket 19), live provider latency numbers (no keys on this machine — A5), and the whole "I ran and tried it" human tail (ticket 19's runbook).
- Boot performs no network/display I/O; settings seed to `~/.thera/settings.json` (or `THERA_SETTINGS_PATH`) on first save with `prewarm_cdp/native_x11` **off** by default.

## Blocked by

- None (fix branch folded; integration/runnable-app is the base).
