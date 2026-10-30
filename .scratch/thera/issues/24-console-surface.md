# 24: Console — the shipped transcript, queue and composer

**Status:** in progress — ready for review (ticket-24-console → integration/hud-v3)
**Blocked by:** none (v3 mockups approved 2026-10-30)
**Source:** approved `docs/design/mockups/console.html` + `docs/design/README.md` §1–4.

## What to build

Port the approved console surface into `src/hud/`, replacing the three-panel
HUD with the transcript + dock:

1. **Shell.** `tokens.css` ported from the mockup (Terminal Dusk tokens, type
   ramp, shared components). No desk/margin inside the window: the app fills
   the viewport. 236px sidebar (brand, Console active, provider block, footer),
   56px page head, one scrolling `.chat-scroll`, dock outside it. Light/dark
   toggle persisted under `thera-theme`.
2. **Transcript.** New pure module `transcript.js` groups chat records into
   turns: a `transcript` record opens a turn; `plan`/`action`/`verdict`/`vision`
   attach to it. Each turn renders a `❯` prompt line, a collapsible run card
   (real tool, args, duration/exit), the verdict, and the vision line. A live
   partial (`view.transcript` while listening, not yet committed) renders as an
   amber prompt with a caret and no action. No invented steps, durations or
   confidence.
3. **Queue.** Stack above the composer, capped at three rows (102px) then
   scrolling. Count, one-click `×`, hides at zero. `Alt+M` interrupts the
   running turn and sends the first queued goal.
4. **Composer.** One card: auto-growing textarea (max 132px), mic toggle with
   the live STT leg, primary action `Queue` while a turn runs / `Send` when
   idle, placeholder + `Enter` hint follow the same state.
5. **Window.** `src-tauri/tauri.conf.json`: 1280×860, min 960×640, normal
   decorated window (not always-on-top, not skip-taskbar). Tray still toggles it.

## Acceptance criteria

- Demo mode (`?demo=1`) renders the canned turn as a transcript with a run
  card; `?demo=2.5` speeds it up.
- Real mode still consumes `hud-event`, `queue-event`, `chat-event` unchanged;
  no new wire frames; `backend/thera/contracts.py` 0-line diff.
- Node tests for `transcript.js` (grouping, running/stopped/done, partial,
  missing fields stay labelled) and for composer mode. `node --test` green.
- Cargo test/check green; pytest untouched-green; mypy untouched.
- Screenshot at 1280×860 dark + light matches the approved console shell
  (sidebar, head, transcript, capped queue, composer).
- Out of scope: memory/settings/first-run pages, chip window, BYOK backend.

## What shipped

**Frontend (`src/hud/`).**

- `tokens.css` — Terminal Dusk ported from the approved mockup; the desk,
  window margins, frame and shadow are removed because the Tauri window *is*
  the page.
- `hud.css` — console layout only: one scrolling transcript, fixed dock, run
  cards, capped queue, composer.
- `index.html` — 236px sidebar (brand + Console only), 56px page head with the
  live state chip, transcript, queue, one-card composer, theme toggle, skip
  link.
- `theme-init.js` — pre-paint theme from `localStorage['thera-theme']`, with
  `?theme=light|dark` as the review hook (wins over storage so a screenshot is
  reproducible). Classic script because the Tauri CSP forbids inline script.
- `app.js` — rewired to the console DOM. Still consumes `hud-event`,
  `queue-event`, `chat-event` unchanged. Adds `hud_interrupt`, `Alt+M`, the
  running-aware composer copy, stick-to-bottom scrolling, theme persistence,
  and the capped queue render.
- `transcript.js` (new) — pure turn grouping and run-card rows: `buildTurns`,
  `turnSteps`, `turnTitle`, `actionOutcome`, `formatArgs`, `turnOutcome`,
  `turnVision`.
- `input.js` — adds `composerMode(running)` (label, placeholder, Enter hint,
  queue note, interrupt hint) beside the existing sendability reducer.
- `demo.js` — two turns, a queue that drains into a running second turn, four
  queued rows so the three-row cap is exercised, ending `executing`.

**Shell / backend.**

- `src-tauri/tauri.conf.json` — 1280×860, min 960×640, decorated, not
  always-on-top, not skip-taskbar.
- `src-tauri/src/ipc.rs` — `BackendCommand::Interrupt` (`{"type":"interrupt"}`)
  plus a wire-shape test.
- `src-tauri/src/sidecar.rs` / `lib.rs` — `hud_interrupt`, same
  `invoke_guard` as `hud_invoke` (no supervisor / dead sidecar is an honest
  error, never a silent success).
- `backend/thera/queue/deferred.py` — `InterruptCommand`, its
  `parse_sidecar_command` case, and the queue-FSM rejection (it is a
  composition command, not a queue command).
- `backend/thera/composition.py` — `CompositionApp.interrupt()` routes straight
  to the shared `AbortToken` (no classifier, no transcript) and returns
  `InterruptRequested`; `stdin_command` dispatches the new arm. `boot()` wires
  the existing token into the app.
- Tests: `test/transcript.test.mjs` (new), rewritten `test/app.test.mjs`,
  composer-mode cases in `test/input.test.mjs`, demo expectations in
  `test/reduce.test.mjs` / `test/chat.test.mjs`; backend union, parse and
  kill-the-step tests.

**Design deviations, all honest.**

- **Run-card rows show the outcome, never a duration.** The wire records carry
  no duration, so a row prints `ok`, `exit 127`, the recorded `reason`,
  `running`, `not run`, or `outcome unavailable`. The mockup's sample durations
  were mockup-only.
- **Each turn's own verdict decides its status.** The live view state only
  describes the last in-flight turn; an earlier turn keeps its recorded
  verdict.
- **A partial turn exists only while `view.state === 'listening'`.** A stale
  `view.transcript` from a finished turn never becomes a new amber partial.

## Deferred (named, not hidden)

- **Sidebar provider block.** The HUD has no `keys_status` answer yet, so a
  per-leg provider state would be invented. It lands with the BYOK surface
  (tickets 26/27). The sidebar ships Console only.
- **Memory / Settings nav rows.** Those pages arrive with tickets 25/26; a row
  here today would be a dead link.
- **Composer mic toggle + voice-state (`nova-3`).** There is no shell command
  that starts/stops capture or reports the STT leg yet. The composer ships
  text-only and its empty state says voice capture is off until connected in
  Settings (tickets 26/27).
- **Steer block.** The mockup's amber `Steered · '…' · <fallback>` block inside an
  interrupted run needs a `steer` record kind on the chat wire. The current
  record kinds are transcript/plan/action/verdict/vision, so the console cannot
  render it without inventing one. It lands with the steer wire record.

These deferrals are also recorded in `src/hud/index.html` beside the elements
that will grow into them.
