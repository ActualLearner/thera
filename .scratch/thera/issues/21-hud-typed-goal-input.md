# 21: HUD typed-goal input — the user can invoke a goal from the GUI

**Status:** merged — milestone-2 PR #18 squash-merged to `main` as `07dffb6` (2026-10-27); reviews: per-ticket GO (+4 folds) + final whole-tree GO + driver fold of the three P3 doc nits (STT docstrings + `.env.example`).
**Blocked by:** none
**Source:** user's manual runbook run 2026-10-26: "the GUI isn't that good (no input box for the chat)". The runbook predicted this gap (checklist step 1: "Tauri: more room once built"). Highest-priority milestone-2 item: demo-visible, keyless-testable.

## What to build

1. **HUD input** (`src/hud/index.html` + `app.js` + minimal CSS): a single-line
   text input + send button in the HUD window. Enter or button sends the text
   as a typed goal. Empty/whitespace-only sends do nothing (no fake frames).
   Clear the box on send. Disable input+button while the shell has no live
   sidecar (the HUD already knows sidecar liveness via the HUD-frame
   presence/liveness conventions — follow app.js's existing signals).
2. **Shell wiring** (`src-tauri`): add a `#[tauri::command]` (e.g.
   `hud_invoke`) that forwards the typed goal to the Agent Backend's stdin as
   `{"type":"invoke","goal":"<text>"}`, via the existing supervisor
   `send_command` path and its failure semantics (no sidecar → honest error
   back to the caller / status at most; no invented frames).
   - `BackendCommand` gains an `Invoke` variant serialized to exactly the
     backend's existing stdin shape — verify against
     `backend/thera/composition.py`'s `stdin_command` contract (the
     `{"type":"invoke","goal":...}` line). The stdin direction is documented
     provisional (ipc.rs header): additive change allowed, MUST NOT alter the
     frozen backend→HUD frames. `backend/thera/contracts.py` stays untouched.
   - Wire the command through Rust's invoke-handler registration (follow how
     the existing cancel path is exposed).
3. **HUD JS bridge**: call the command through `window.__TAURI__.core.invoke`
   (withGlobalTauri is on) guarded for non-Tauri (static serve) contexts —
   degrade to a labelled no-op (follow whatever pattern demo.js/app.js use for
   the missing bridge).

## Acceptance criteria

- Typing a goal + Enter/pressing send, with a headless-faithful backend
  running, moves the HUD through the same states as checklist step 1:
  `listening` → (with keyless backend) `stopped` + the honest planning-
  failure **chat verdict record appears in the HUD Chat panel**.
- Rust unit test: `Invoke` serializes to the exact stdin JSON (mirror the
  existing cancel-command round-trip test).
- Node tests for the input wiring per repo's `test/*.test.mjs` conventions
  (hermetic, no Tauri runtime).
- Full gates: cargo check/test, node --test, pytest (backend untouched except
  none), mypy untouched-clean, `contracts.py` 0-line diff.
- Out of scope: voice/mic UI, queue UI changes, HUD visual redesign beyond
  the one input row.

## Implementation note (2026-10-26)

- Backend python: **zero changes** (`git diff main -- backend` is empty;
  `contracts.py` 0-line diff). The backend's ticket-19 stdin contract already
  accepts `{"type":"invoke","goal":…}` (`parse_sidecar_command` →
  `InvokeGoalCommand` → `stdin_command` `_typed_goal`).
- `src-tauri/src/ipc.rs`: `BackendCommand::Invoke { goal }`, serde-tested to
  serialize to exactly `{"type":"invoke","goal":"…"}` (mirrors the
  cancel-command round-trip test).
- `src-tauri/src/sidecar.rs`: new `#[tauri::command] hud_invoke(app, goal) ->
  Result<(), String>` — checked against the supervisor's live status first, so
  a missing/dead sidecar is an *honest error back to the caller*, then
  forwarded via the existing `send_command` path (its fire-and-forget
  semantics unchanged). Registered in `lib.rs` beside `cancel_goal`.
- HUD: new pure module `src/hud/input.js` (input-row state machine +
  `normalizeGoal`), input/send row in `index.html` footer, minimal CSS in
  `hud.css`, wiring in `app.js` (`hud_invoke` on Enter/click via
  `window.__TAURI__.core.invoke`).
- Liveness/enablement: the row sends only when the shell bridge exists AND
  the shell's existing `sidecar_status` command reports a live sidecar; the
  query is re-issued after every HUD frame (frames prove the bridge) and
  after every send, so a mid-flight sidecar death re-disables the row. No
  polling, no timers. Without a bridge the row is present, disabled, and a
  labelled no-op — same degrade pattern as the existing no-bridge boot path.
- Blank/whitespace input sends nothing and never clears the box; a usable
  goal is trimmed exactly once (`normalizeGoal`) before it leaves the HUD.
- Tests (written first, watched failing): `test/input.test.mjs` (pure state
  machine + normalization, 8 tests) and `test/app.test.mjs` (new in-DOM
  simulation: fake document/element shims booting the real app.js paths, 7
  tests). Rust: the exact-serialization/round-trip test in `ipc.rs`.
- Gates: `cargo check --all-targets` ok, `cargo test` 19 passed, `node --test
  test/*.test.mjs` 70 passed / 0 failed.
