# 29: Chip — the ambient surface

**Status:** merged — `22b5eb2` (squash on `integration/hud-v3`)
**Blocked by:** 24 (tokens)
**Source:** approved `docs/design/mockups/chip.html`, README §4 Chip.

## What to build

- A second Tauri window `chip`: frameless, transparent, always-on-top, ~360px,
  skip-taskbar, positioned bottom-centre or remembered.
- Four states: idle (faint, no label), listening (amber pulsing dot +
  equaliser), executing (teal spinner, `working`), goal (teal, ellipsised).
- Quick composer expands above the pill: mic, input, send, `Enter` sends,
  `Esc` collapses, `Ctrl+Space` toggles.
- Shares the console's tokens and state; no second source of truth. The chip
  and console are two views of the same HUD state.

## Acceptance criteria

- Chip state follows the same `hud-event` stream; no fabricated state.
- Reduced motion keeps the state cues, stops ambient motion.
- Screenshot parity for the four states + open composer.
- `Ctrl+Space` global toggle works on X11; if the platform refuses the
  accelerator, the UI says so instead of pretending.

## What shipped

- `src-tauri/src/chip.rs`: separate frameless / transparent / always-on-top
  380×84 chip window, bottom-centre, `Ctrl+Space` registered through
  `tauri-plugin-global-shortcut`. A refused registration is reported verbatim
  and the hint is removed rather than promised.
- `src/hud/chip*.{html,css,js}`: one view over `hud-event` (idle, listening,
  executing, goal from the latest real transcript); the composer grows the
  window through `chip_set_composer` and sends a real `hud_invoke`; failures
  keep the text and name the reason. Console `Esc` is `hud_to_chip` in real
  mode only.
- Until the first-run marker exists the chip is hidden and `Ctrl+Space` opens
  the console, so setup cannot be skipped by sending a goal from the chip; a
  verified `first_run_complete` reveals it.

## Deferred

- **No mic button.** The ticket's composer sketch includes a mic, but the app
  has no live mic-toggle command, so a mic control would be a dead button
  promising capture it cannot start. Voice starts in the console; the chip
  shows state and accepts typed goals. This is a deliberate honesty deferral,
  recorded here rather than shipped as a disabled placeholder.
