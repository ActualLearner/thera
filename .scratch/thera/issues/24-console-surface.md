# 24: Console — the shipped transcript, queue and composer

**Status:** in progress — integration/hud-v3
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
