# 06: Grounding resolver — CDP DOM → Chrome AX → EWMH

**Status:** implemented — branch `feat/ticket-06-grounding-resolver` (`a15e214`); verify tests, then PR
**Blocked by:** 00

**What to build:**

- [x] `grounding/cdp.py`, `grounding/ewmh.py`, `grounding/resolver.py` + tests
- [ ] Capability-first ordering per ADR-0006: skip rungs the profile rules out; waterfall only when unknown
- [ ] Live resolution every action — never cached; `no_grounding` when all fast paths miss (vision is Tier-2-only, ticket 14)
