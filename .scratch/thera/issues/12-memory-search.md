# 12: memory_search (implicit trigger)

**Status:** ready
**Blocked by:** 04, 05

**What to build:**

- [ ] `memory_search` in Tier 1's allowlist; Nano calls it when the Live Window / Compact Summary cannot satisfy a reference (e.g. "Thursday")
- [ ] Vector search over `episodes.db`; top hits returned for planning
- [ ] Powers deictic resolution: "undo that" → most recent matching antecedent + liveness check (`pc_state_snapshot()`), one honest sentence on liveness failure
