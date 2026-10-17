# 07: OSController + Executor expansion

**Status:** partially delivered by 01 (`executor.py`, `linux.py`); remainder ready
**Blocked by:** 00

**What to build:**

- [x] Single-threaded Executor, hooks, first-dispatch latency event
- [ ] LinuxController tools beyond xdg-open: `xdotool`, `wmctrl`, `bash` (OSController policy-bounded), `gui_click` via the GroundingResolver
- [ ] Escalation hook point for Tier 2 (milestone 2) — failures are reported, not repaired, until then
