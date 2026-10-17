# 10: Barge-in — interrupt classifier → Abort / Steer / Ignore

**Status:** ready
**Blocked by:** 03, 07

**What to build:**

- [ ] During execution, barge-in audio → `ClassifierClient` → `abort/steer/enqueue/ignore` (<100ms, target ~30ms)
- [ ] `Abort`: kill current step, leave state as-is, no undo. `Steer`: abort + replan. `Ignore`: nothing

`Enqueue` is ticket 11. Thresholds calibrated after milestone-1 measurement (ADR-0003).
