# 28: First run — three reversible choices

**Status:** backlog — after 24, 26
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
