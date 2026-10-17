# 04: PC Profile + capability probe

**Status:** wip — branch `feat/ticket-04-pc-profile` (`cebf5ef`, paused for rate limits; verify tests on resume)
**Blocked by:** 00

**What to build:**

- [x] `memory/pc_profile.py`, `memory/capabilities.py`, `memory/probe.py` + tests (committed on the branch)
- [ ] Boot build: installed apps (`.desktop` parse), PATH binaries, common dirs, session type
- [ ] Per-app capability flags (`has_cli/has_dom/has_a11y/is_canvas`), lazy probe on first action, cached until app close + 24h TTL (ADR-0006)
