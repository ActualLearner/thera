# 28: First run — three reversible choices

**Status:** merged — `8c89666` (squash on `integration/hud-v3`)
**Blocked by:** 24 (shell), 26 (settings routes), 27 (key store)
**Source:** approved `docs/design/mockups/first-run.html`, README §4 First run.

## What to build

- New `first-run.html` + `first-run.js` in the shell, with the setup rail
  (01 Voice / 02 Memory / 03 Providers) and the primary action pinned in a
  dock outside the scroll.
- Voice: capture off by default, flat waveform, honest typed-goals-still-work
  line. Memory: path, append-only tag, no field list. Providers: one `Connect`
  per leg (opens Settings providers), honest skip consequence.
- Reached when no first-run marker exists; "Start with the console" writes the
  marker and opens the console.

## Acceptance criteria

- Keyless path is explicit: typed goals run and end `stopped` with the planner
  reason named; no invented transcript.
- Node tests for the setup state machine; headless interaction pass.
- Screenshot parity at 1280×860 dark + light.

## What shipped

- `src-tauri/src/first_run.rs`: Rust-owned marker at `~/.thera/first-run.json`
  (or `THERA_FIRST_RUN_PATH`), presence-based on a **regular file**, atomic
  0600 write with a unique temp name. A directory or unreadable entry reports
  `completed:false` with the real reason; a verified write reveals the chip.
- `src/hud/first-run-gate.js`: the console redirects to `first-run.html` only
  when the marker is missing; status errors fail open to the console and demo
  never redirects.
- `src/hud/first-run.html` / `.js` / `-view.js`: real `settings` / `keys`
  frames, Voice `settings_set` with `applies next launch`, Memory's real path
  + copy, Provider rows `Connect` / `Manage in Settings`. The dock shows the
  `Ctrl+Space` hint only when `chip_status.registered` is true.
- The chip stays hidden until setup completes (see ticket 29); `Ctrl+Space`
  before then opens the console instead.
