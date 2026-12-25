# ADR-0008: Schema library, mypy ratchet, and algebraic-decision policy

**Status:** Accepted in part: msgspec and strict mypy stay. The frozen contracts file is gone; `protocol.py` took its place

**Date:** 2026-10-23

## Context

The 2026-10-20 standards upgrade added B1 (strong typing + mypy gate), B2
(schema-driven parsing at trust boundaries), and B3 (algebraic/tagged-union
decisions) to `docs/agents/coding-standards.md`. Those rules are
library-independent; ticket 17 must *select the tooling* and pin the policies.
B8's lean-dependency rule tilts the schema-library default toward **msgspec**;
the decision below is made with data, not just the tilt.

## Decision

### 1. Schema library: `msgspec` (pinned `>=0.22`)

| # | Option | Typed by default | Validation errors | Deps added | Verdict |
|---|---|---|---|---|---|
| 1 | **msgspec** | Yes — `Struct` fields are typed; mypy-clean type stubs ship in the package (verified: `mypy` checks our schema module with no stub package) | `msgspec.ValidationError` / `DecodeError` — precise path-in-error messages | `msgspec` only (no transitive runtime deps — verified: install pulls nothing else) | ✅ **Selected** |
| 2 | pydantic-v2 | Yes | `ValidationError` with rich diagnostics | `pydantic` + `pydantic-core` (Rust ext) + `annotated-types` + `typing-extensions` | Rejected for now: heavier dependency footprint for the same job at our boundaries |

- *Verified locally (this machine, 2026-10-23):* `msgspec 0.22.0` installs with
  no transitive dependencies; `mypy 2.4.0` type-checks a `msgspec.Struct`
  module cleanly. **Unverified (vendor-reported):** msgspec's throughput
  claims (~50–80x `json` + validation vs pydantic-v2 on the project's
  benchmarks) — we have not measured it here, and our boundary volumes are
  tiny (one settings file, one HTTP response per utterance), so performance
  played no part in this decision.
- B8 verdict: schema validation is exactly the "tedium dominates" category
  (broad schema-validation tooling), so a dependency wins by default. msgspec
  is the leanest typed option; pydantic-v2's extra machinery buys nothing we
  need. Revisiting with data is a post-hackathon decision.

### 2. Validation errors map onto `degraded_reason` at the seam (A3)

A schema failure is **a documented degradation at the same seam, never an
exception dumped into app paths** (B2). The mapping policy:

- The converting seam keeps its **existing `degraded_reason` wording** for
  every failure mode that existed before the conversion (tests pin those
  strings; ticket 17's conversions must not rewrite them).
- A schema failure that is *new* (previously impossible or silently absorbed)
  degrades with a reason string in the same voice: `"<what> is not a valid
  <shape>: <detail>"`.
- No `msgspec` exception type ever escapes a public seam method. The seam
  catches, logs, labels, degrades.

### 3. mypy gate (B1)

- `mypy` is a dev-dependency; config lives in `backend/pyproject.toml`
  (`[tool.mypy]`), checking `thera` and `tests`.
- **Green-then-ratchet:** the gate lands at the highest global level that is
  green without touching frozen `contracts.py` behaviour
  (`check_untyped_defs = true`, `no_implicit_optional = true`,
  `warn_unused_ignores = true`, `warn_redundant_casts = true`;
  `disallow_untyped_defs` is **not** global yet — the codebase predates the
  gate and tightening it repo-wide is a separate ratchet PR, not ticket 17).
- **Deliberate `tests.*` carve-out (milestone-2 follow-up):** the landing
  configuration keeps `check_untyped_defs = false` for `tests.*` via a
  per-module override. This is *not* an accident and *not* a general
  exemption: test doubles predate the gate, and checking untyped test bodies
  now would surface pre-existing typing debt that would block the landing
  under the B1 ratchet rule. `thera.*` is checked with untyped defs on. The
  ratchet applies to `tests.*` too (milestone-2: a PR may not lower
  *current* strictness, and flipping `tests.*` to `check_untyped_defs =
  true` is the planned follow-up ticket, not an open-ended exception).
- Unimportable third-party deps (`python-xlib`, `websocket-client` — no
  stubs) are handled with per-module `ignore_missing_imports` overrides, not
  a global blanket.
- **Ratchet rule:** a PR may not lower the strictness level of any module it
  touches (B1). The per-module strictness map is documented in the PR body
  of the gate commit.
- Frozen `contracts.py` is the typing spine; mypy may re-touch it only via
  comments (A1).

### 4. Algebraic/tagged-union policy (B3)

- Every decision-like value is a tagged union: one frozen base +
  discriminated variants (enum discriminator), dispatched via `match` with
  `typing.assert_never` as the unreachable arm.
- Exhaustiveness is verified **at least once in tests** so a new variant
  fails a test, not a run. For enum-discriminated dataclasses the test
  iterates the live enum through an exhaustive `match` (a new enum member
  fails the test at runtime).
- Rust unions (`DeathPlan::Restart | DeathPlan::GiveUp` in
  `src-tauri/src/sidecar.rs`) are **compiler-enforced**: both `match plan`
  sites have no wildcard arm, so a new variant fails to compile — the
  language guarantee B3 asks tests to provide. No Python test can or should
  mirror that; this ADR is the record of where DeathPlan's exhaustiveness
  evidence lives.

## Consequences

- `msgspec` joins the backend runtime dependencies (B8-permitted).
- Trust boundaries convert **opportunistically, one boundary per PR**
  (ticket 17's rule): settings.json, PC-profile load, episodes rows, the
  classifier answer map, CDP `/json` + evaluate/AX/box-model replies. Ticket
  17 converts the classifier answer map; the rest land as their boundaries
  are touched.
- Hot inner loops (endpointing per-chunk cadence, grounding waterfall,
  Executor steps) stay schema-free (B2's boundary-only rule).
- `contracts.py` stays frozen throughout (A1); schema types are written
  *against* its frozen dataclasses, never replacing them.

## Out of scope

- Rewriting the per-question answer validation in `jev_client.py` as a strict
  per-question schema: the per-question validators already degrade with
  stable, test-pinned wording, and moving that validation to the boundary
  would rewrite those strings (violating this ADR's mapping policy). A future
  boundary conversion may take it when the wording is allowed to move.
- Rust-side schema work (serde already provides B2/B3 there).
