# 06: Grounding resolver — CDP DOM → Chrome AX → EWMH

**Status:** implemented — branch `feat/ticket-06-grounding-resolver` (merge `8cf3e44` + capability-first wiring); verified headlessly against fake seams (no real Chrome/CDP, no X display): pytest 283 / node 29 / cargo 17 green; live Chrome AX + wmctrl run pending a desktop session. PR next.
**Blocked by:** 00

**What to build:**

- [x] `grounding/cdp.py`, `grounding/ewmh.py`, `grounding/resolver.py` + tests
- [x] Capability-first ordering per ADR-0006: skip rungs the profile rules out; waterfall only when unknown
- [x] Live resolution every action — never cached; `no_grounding` when all fast paths miss (vision is Tier-2-only, ticket 14)
