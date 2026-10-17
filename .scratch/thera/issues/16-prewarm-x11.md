# 16: Pre-warm service + persistent X11 client

**Status:** ready (performance)
**Blocked by:** 06, 07

**What to build:**

- [ ] CDP/AX warmed on app sighting, off the action path
- [ ] Long-lived X connection replacing per-action `wmctrl`/`xdotool` spawns (~1ms vs ~30ms)
