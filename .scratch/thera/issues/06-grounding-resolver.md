# 06: Grounding resolver — CDP DOM → Chrome AX → EWMH

**Status:** done (PR #8, merge `a087421`, 2026-10-19) — capability-first wiring + review folds landed. Verified headlessly against fake seams (no live Chrome/CDP/X display): pytest 319 · node 29 · 0 contract lines. **Pending a desktop session** for live Chrome-AX + real `wmctrl`/`xprop` runs.
**Blocked by:** 00

**What to build:**

- [x] `grounding/cdp.py`, `grounding/ewmh.py`, `grounding/resolver.py` + tests
- [x] Capability-first ordering per ADR-0006: skip rungs the profile rules out; waterfall only when unknown
- [x] Live resolution every action — never cached; `no_grounding` when all fast paths miss (vision is Tier-2-only, ticket 14)
