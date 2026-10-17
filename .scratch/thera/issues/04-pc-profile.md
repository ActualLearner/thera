# 04: PC Profile + capability probe

**Status:** done — branch `feat/ticket-04-pc-profile`, PR pending (2026-10-17)
**Blocked by:** 00

**What to build:**

- [x] `memory/pc_profile.py`, `memory/capabilities.py`, `memory/probe.py` + tests (committed on the branch)
- [x] Boot build: installed apps (`.desktop` parse), PATH binaries, common dirs, session type — `boot_pc_profile()` (ADR-0002: scan fresh + atomically persist every boot; stale/corrupt file is overwritten, never read)
- [x] Per-app capability flags (`has_cli/has_dom/has_a11y/is_canvas`), lazy probe on first action (`CapabilityService` over `CapabilityStore` + `CapabilityProbe`), cached until app close + 24h TTL (ADR-0006)
