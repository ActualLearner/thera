# 29: Chip — the ambient surface

**Status:** backlog — after 24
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
