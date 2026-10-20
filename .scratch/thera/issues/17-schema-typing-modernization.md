# 17: Schema + typing modernization (strong typing, schema parsing, algebraic)

**Status:** ready — pending ADR-0008 decision (by this ticket's own implement cycle, not before)
**Blocked by:** 00 (process), hands off ADR-0008-candidate write before starting
**Decided by:** 2026-10-20 retro + user standards upgrade

**What to build:**

- [ ] ADR-0008: schema library decision (pydantic-v2 vs msgspec — B8's lean-dependency rule now tilts the default toward **msgspec**; decide with data, pinning how validation errors map onto our `degraded_reason` strings), mypy strictness ratchet policy, algebraic/tagged-union policy. Cites `docs/agents/coding-standards.md` B1–B3 as the requirements; the ADR chooses the tooling.
- [ ] mypy as a dev-dependency + CI step (`backend/tests` + `backend/thera`), config landing green at the current ratchet level; document the per-module strictness map in the PR body. New/touched modules may not regress strictness.
- [ ] Schema types at every **trust boundary** (per B2): `settings.json` load/save, PC-profile load, episodes rows written/read, classifier answer map, CDP `/json` + evaluate/AX/box-model replies. Conversion is **opportunistic and one-boundary-per-PR** (not a single sweeping parse rewrite); each boundary conversion carries an A3-labelled degradation (schema failure = degraded result at the same seam, with `degraded_reason` wording preserved — no exception dumped into app paths).
- [ ] `contracts.py` stays **FROZEN** through all of this: schema types are written against its frozen dataclasses, never replacing them; the only in-repo code that may gain a schema rewrite is the trust boundary itself (what crosses the wire or the disk).
- [ ] Exhaustiveness tests (`typing.assert_never` / exhaustive `match`) added for: `InterruptVerdict`, `CompletenessVerdict`, `DeathPlan`, `EndpointDecision`, `SettingsStatus`. This is 5 tiny tests, do them in one PR.
- [ ] Reviewer checklist B4 (unit-boundary re-derivation, schema-at-boundaries, algebraic, mypy-no-regress) enforced in the two-axis review for the rest of milestone 1.

**Explicitly out of scope:**
- Rewriting hot inner loops (endpointing per-chunk cadence, grounding waterfall, Executor steps) to validate per-call — B2's boundary-only rule.
- Changes to `contracts.py` shape (any needed change = new ADR, not this ticket).
- Rust-side work (serde covers B2/B3 there; twice-check only that IPC mirroring matches, which is ticket-02/11 territory, not an effort sink here).

**Deliverable shape:** aim for ≤4 PRs (ADR → mypy gate → exhaustiveness tests → one boundary conversion), each green, not one big bang. The user asked for this as a *standing upgrade* to standards, not a rewrite sprint — it lands opportunistically as trust boundaries are touched anyway (tickets 10–15).
