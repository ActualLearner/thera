# 13: AT-SPI2 grounding (desktop apps)

**Status:** done (implemented on `feat/ticket-13-atspi`; live AT-SPI2 verification pending a desktop session)
**Blocked by:** 06

**What to build:**

- [x] AT-SPI2 rung of the resolver for native GTK/Qt/Electron apps (~100–500ms)
- [x] Capability profile decides whether this rung is tried at all

## Notes / status

- `backend/thera/grounding/atspi.py`: `AtspiClient` (tree read + match),
  `PyatspiAccess` (real read-only adapter), `probe_pyatspi` (read-only
  bindings/bus availability), and two B3 tagged unions:
  `AtspiLookupResult` (`hit` | `miss` | `error`) and
  `AtspiCapabilityResult` (`available` | `unavailable` | `probe_error`).
  Exhaustiveness is pinned in tests via `describe_*` + `assert_never`.
- Waterfall: DOM → AX tree → **AT-SPI2** → EWMH (`Resolver.rung_order`).
  Profile gate: AT-SPI2 is in the ladder only for an unknown profile or
  `has_a11y=True, has_dom=False`; a DOM-capable profile (browser/webview) never
  touches it (ADR-0006 chromium example), and `has_a11y=False` excludes it.
- Runtime capability gate: `AtspiClient.capability()` wraps the injectable
  probe; unavailable or raising probes skip the rung with a labelled
  `AT-SPI2 rung skipped: …` reason. Tree-read timeouts/errors degrade to a
  labelled miss, never an exception into `resolve` (A3); an unhandled union
  variant still hits `assert_never` (B5).
- Output contract: `GroundingResult(found=True, x, y, method=AT_SPI2)` with
  screen-pixel coordinates — the same `(x, y, method)` shape the CDP rungs and
  EWMH produce. AT-SPI2 `DESKTOP_COORDS` needs no dpr conversion.
- `DEFAULT_TIMEOUT_MS = 500` is ticket 13's **design target (~100–500 ms), not
  measured** (A5). No latency number here was benchmarked.
- Tests: `backend/tests/test_atspi.py` (59 new) use in-process fakes for the
  access seam, the probe, and a fake `pyatspi` module (traversal, frame
  selection, extents, states, timeout, corrupt-child skip). Full suite:
  **591 passed** (was 532). `node --test`: 29. `backend/thera/contracts.py`:
  0 diff lines.

## Honest pending

- **Live AT-SPI2 verification is pending a desktop session.** This box has no
  desktop session and no `gi`/`pyatspi` bindings, so `PyatspiAccess`'s actual
  `pyatspi`/D-Bus calls and `probe_pyatspi`'s real-machine answer are
  unverified; only their traversal/parsing logic is tested against a fake
  module. No fake passes were used to claim otherwise.
- Per-app `has_a11y` probing remains ticket 04's conservative default
  (`False`); until that probe is wired to a real per-process AT-SPI2 query,
  profiled apps will skip AT-SPI2 on a live desktop and the rung runs only on
  the unknown-profile waterfall. `probe_pyatspi` answers machine-level
  availability (bindings + bus), not per-app tree presence.
- Role filtering (label-vs-button false positives) is deliberately deferred
  until a live tree can be inspected; matching currently mirrors the CDP
  text walk (exact > substring, smallest area wins).
