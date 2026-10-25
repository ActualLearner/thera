# 17: Schema + typing modernization (strong typing, schema parsing, algebraic)

**Status:** done — merged to `integration/milestone-1` as `40346a8` (2026-10-23)
**Blocked by:** 00 (process), hands off ADR-0008-candidate write before starting
**Decided by:** 2026-10-20 retro + user standards upgrade

**What to build:**

- [x] ADR-0008: schema library decision (pydantic-v2 vs msgspec — B8's lean-dependency rule now tilts the default toward **msgspec**; decide with data, pinning how validation errors map onto our `degraded_reason` strings), mypy strictness ratchet policy, algebraic/tagged-union policy. Cites `docs/agents/coding-standards.md` B1–B3 as the requirements; the ADR chooses the tooling. → **Landed:** `docs/adr/0008-schema-library-and-mypy-ratchet.md` (`20b2a91`).
- [x] mypy as a dev-dependency + CI step (`backend/tests` + `backend/thera`), config landing green at the current ratchet level; document the per-module strictness map in the PR body. New/touched modules may not regress strictness. → **Landed:** `e559253`; strictness map lives in the PR #13 body; CI now runs pytest + mypy for real (was scaffold echoes).
- [x] Schema types at every **trust boundary** (per B2): `settings.json` load/save, PC-profile load, episodes rows written/read, classifier answer map, CDP `/json` + evaluate/AX/box-model replies. Conversion is **opportunistic and one-boundary-per-PR** (not a single sweeping parse rewrite); each boundary conversion carries an A3-labelled degradation (schema failure = degraded result at the same seam, with `degraded_reason` wording preserved — no exception dumped into app paths). → **Landed:** one boundary this ticket (classifier answer map, `6d9413a`); the rest are milestone-2 opportunistic conversions by the ticket's own rule.
- [x] `contracts.py` stays **FROZEN** through all of this: schema types are written against its frozen dataclasses, never replacing them; the only in-repo code that may gain a schema rewrite is the trust boundary itself (what crosses the wire or the disk). → **Verified:** diff 0 lines at every commit and at the merge.
- [x] Exhaustiveness tests (`typing.assert_never` / exhaustive `match`) added for: `InterruptVerdict`, `CompletenessVerdict`, `DeathPlan`, `EndpointDecision`, `SettingsStatus`. This is 5 tiny tests, do them in one PR. → **Landed:** `backend/tests/test_exhaustiveness.py` (`392ab1c`) — InterruptLabel dispatch, classifier evidence space, EndpointReason, SettingsStatus, closed `InterruptDecision` variant set. `DeathPlan` is Rust-side: compiler-enforced at `sidecar.rs` (ADR-0008 §4 documents where the evidence lives).
- [x] Reviewer checklist B4 (unit-boundary re-derivation, schema-at-boundaries, algebraic, mypy-no-regress) enforced in the two-axis review for the rest of milestone 1. → In force; the final two-axis review on the integration branch runs it against everything.

**Explicitly out of scope:**
- Rewriting hot inner loops (endpointing per-chunk cadence, grounding waterfall, Executor steps) to validate per-call — B2's boundary-only rule.
- Changes to `contracts.py` shape (any needed change = new ADR, not this ticket).
- Rust-side work (serde covers B2/B3 there; twice-check only that IPC mirroring matches, which is ticket-02/11 territory, not an effort sink here).

**Deliverable shape:** aim for ≤4 PRs (ADR → mypy gate → exhaustiveness tests → one boundary conversion), each green, not one big bang. The user asked for this as a *standing upgrade* to standards, not a rewrite sprint — it lands opportunistically as trust boundaries are touched anyway (tickets 10–15).

## Comments

**2026-10-23 — implementer landing log (feat/ticket-17-schema → merged `40346a8`):**

- 4 commits, exactly the prescribed shape: ADR (`20b2a91`) → mypy gate (`e559253`) → exhaustiveness tests (`392ab1c`) → one boundary conversion + CI gate (`6d9413a`).
- mypy clean at landing: 74 source files, no issues. Product side got `@final` + closed union aliases (`InterruptDecisionUnion`, `StoppingDecision`, `X11AttemptResult`, `TakePendingResult`), nested single-subject matches in the deferred-queue and barge-in reducers (mypy cannot prove tuple-pattern exhaustiveness), an explicit `AssertionError` for the x11 pool's impossible pairs (assert_never was the wrong tool there — the invalid pairs are *meant* to be reachable type-wise), `TypeGuard` `_is_int`, and caller-invariant asserts where an `Optional` was guarded upstream.
- Tests: 5 exhaustiveness proofs; test doubles annotated/cast at deliberate-misuse sites; 14 stale `type: ignore` comments removed.
- Suites at merge: **882 pytest · 55 node · contracts 0 lines**; merge commit `40346a8` on `integration/milestone-1`.

**2026-10-25 — final-review close-out:**

- Status **done**; all delivered boxes remain ticked, and the deferred trust
  boundaries (settings.json, PC-profile load, episodes rows, CDP replies)
  are deliberately reserved to **milestone 2** per this ticket's own
  one-boundary-per-PR rule and ADR-0008 §1's consequences.
- mypy ratchet detail after the M-C fix: the `tests.*`
  `check_untyped_defs=false` override is documented as a **deliberate
  landing carve-out with a milestone-2 flip** (ADR-0008 §3 and the
  `backend/pyproject.toml` comment now agree; previously the ADR was silent
  while the pyproject comment leaned on it).
- Exhaustiveness canary strength after M-E/M-F: the classifier_evidence
  proof now derives the union from the live annotation, and the two
  ADR-0008 §2 seam wording strings are pinned verbatim in
  `test_contract_breaks_degrade_with_the_pinned_adr_wording`.
