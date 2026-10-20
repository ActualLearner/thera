# Thera coding standards

Enforced-in-practice standards for this repo. **Every rule here has a concrete originating incident** — this file records what worked, not aspirations. The adversarial reviewer enforces the checklist at the bottom on every PR round. Anything without an "origin" line in its section is allowed to be aspirational *until it earns enforcement*; everything below did.

Owner/doc: `docs/agents`. Companion to `docs/agents/agent-workflow.md` (the per-ticket process) and `CONTEXT.md` (vocabulary). Schema-library and mypy-strictness **selections** (not the rules themselves) live in ADRs as they're made, e.g. ADR-0008 candidate.

Philosophical anchor: **The Pragmatic Programmer** (Hunt & Thomas) — DRY, orthogonality, design-by-contract, crash early, explicit state machines, tracer bullets. This file is that book's rules as *this repo* enforces them, with the originating incident next to every rule.

---

## A. The eight standing rules (enforced since tickets 2–9)

### A1. Frozen contracts file
`backend/thera/contracts.py` never changes on a branch. Reviewer runs `git diff main...HEAD -- backend/thera/contracts.py` and must see **zero lines** every round. Contract evolution is an ADR-level decision, never a ticket-level commit.
*Origin: ticket 0. Enforced every round since; 6 tickets, zero touches.*

### A2. Injectability
Every external touch is an injectable seam: paths, clocks, message transports, subprocess runners, capability sources. Tests dial **zero network**, spawn **zero processes**, take **zero sleeps**. If a test needed a real filesystem/chrome/wmctl to pass, the seam is wrong, not the test.
*Origin: tickets 1–4; every unit-level bug since then was found *because* the seam was real (PR #8's param-recorder caught the `backendNodeId` wire-shape defect; ticket-7's fake-runner + recording probes caught the `X=/bin/echo id` bypass).*

### A3. Best-effort / corrupt-data-claims-nothing
Corrupt, missing, dead, or unknown-shaped data **claims nothing**: returns a labelled degraded result (`degraded_reason`, `saved=False reason=…`, `found=False`, `no-evidence`) and never raises out of a public seam method. App paths never crash on machine failure. Silence evidence is *never* fabricated from unclear input.
*Origin: tickets 1–9, tightened by reviewer rounds repeatedly (PR #8's "garbage geometry claimed success"; PR #10's unreadable-file refusal).*

### A4. Fail-loud only at constructor misuse
`raise ValueError` appears only where misuse is a **call-site bug, not data** (constructor bounds, unknown script question key). Data problems degrade (A3). Shape decisions that depend on host shell semantics (e.g. `bash -c` assignment-prefix parsing) are **parse-time policy decisions, tested as such**, not runtime assumptions.
*Origin: ticket 7 (`X=/bin/echo id` was executed, reviewer round-1 HIGH); the fix's grammar is the current `CommandPolicy`.*

### A5. Honesty in constants and measurements
Any timing/latency/size number written anywhere (code, ticket, PR body, ADR) is either **measured from this repo** with a probe script, or labelled **"design target, not measured."** Never third-party hearsay presented as ours; every number in research docs carries `verified` / `unverified` from source.
*Origin: PR #7's Jev survey (every number flagged), ticket 9 (400/350 ms as targets).*

### A6. Docstring parity
A docstring claims behavior only that the code does. Reviewer greps this **every round** — six tickets in, it has caught five overclaims (transport window-hint claim, `_box_model` param claim, `answers`-wrapper claim, `Never raises` claim, `corrupt` signal claim). A docstring that gets ahead of the code is a defect, not a todo.
*Origin: tickets 3, 6, 8 reviewer catches.*

### A7. Test honesty
- A passing test must **exercise the real path** it names (ticket-03's double-wrapped helper and ticket-09's unused `classifier.raises` stub are prior FAILING-that-class evidence — both were caught in review).
- Expected values in math tests are **independently derived** (CPU-side arithmetic, not "the function says 245"). Formula-as-test is banned for unit conversions.
- Degraded paths are **pinned as degraded**, not silently exercised as success (an `assert` on the degraded cause exists, where the code's guarantee is the point).
*Origin: PRs 7, 8, 9 reviewer rounds.*

### A8. DRY, orthogonal, SOLID — **with the tie-breaks**
- **Orthogonality beats DRY when they conflict.** The fixed `.tmp` name (tickets 3–5 review forever, PR #10 re-flag) and PR #8's dead `_SHADOW_PIERCE_EXPRESSION` are both cases where "reuse a name/shape" created real coupling or a false claim. Near-identical-but-semantically-different code staying separate is correct.
- **Independently derived test values are intentionally un-DRY.** Two tests may compute the same number differently on purpose (one from the spec, one from the implementation) — do not "consolidate" them.
- SRP/DIP are already the house style at module seams (every transport is a Protocol-not-a-class, every seam is one responsibility). **Do not add interface ceremony without a second concrete implementation waiting** — YAGNI is what keeps this reviewable.
*Origin: ticket-4 store/PR #3 reviewer notes, PR #8 L1, PR #10 reviewer round, coding-standards retro.*

---

## B. New rules (2026-10-20 standards upgrade)

### B1. Strong typing + mypy gate
Python matches the Rust side's guarantee. Policy:
- **mypy runs in CI** on `backend/thera` and `backend/tests` (dev-dependency; `mypy` config in `backend/pyproject.toml`). Green-then-ratchet: land at a passing level, then tighten per-module (`disallow_untyped_defs`, then `strict`); **a PR must not regress the strictness level** of any module it touches.
- No untyped `def` in production code paths (stubs/`...` for the frozen `Protocol`s are fine). Every public seam return is a concrete type — **no raw `dict` crossing a module boundary** (that's what A3's labelled-degraded results and A2's transport Protocols already are; `dict` mainly has to not sneak back in). `Any` is banned except at a documented `# type: ignore[reason]` line, reviewed like code.
- The **frozen** `contracts.py` may not gain/must not gain a type-driven rewrite during this ratchet; it is already the typing spine (frozen dataclasses). When mypy re-touches it, only comments may change.
*Origin: ticket-9 retro decision (2026-10-20). Ticket-17 installs the CI gate.*

### B2. Schema-driven parsing at trust boundaries
A **schema type** (library per ADR-0008-candidate decision: pydantic-v2 or msgspec — the *rule* is library-independent) is the single parsing/validation authority at every **trust boundary**:
- HTTP request/response bodies (classifier client talk, Nebius/NIM calls),
- JSON files on disk (settings, PC profile, episodes rows),
- IPC frames crossing the shell boundary (Rust already enforces this with serde — the Python mirrors must be schema-generated, not hand-transcribed),
- subprocess-parsed text that lands in a typed struct (EWMH, `wmctrl` land here),
- **not** the hot inner loops (endpointing per-chunk cadence, the grounding waterfall runtime, Executor step execution) — those stay frozen-dataclass-lean; a schema check belongs where data *enters* the process, not where it flows once per millisecond.

What this guarantees is the **DbC triangle for free**: the schema type carries the precondition (wire shape), the constrained/`Annotated` fields carry the invariants (type-safe ranges, >0 length), and a schema-*validated* return type carries the postcondition. The reviewer's A3 guarantee (claims-nothing + `degraded_reason`) is preserved by construction: **schema-validation failure is a documented degradation at the same seam, never an inner-loop exception.**
*Origin: 2026-10-20 standards decision; ticket 17 converts the conversion sites.*

### B3. Algebraic modeling of decisions
Every decision-like value is a **tagged union**: one frozen base + discriminated variants (enum discriminator), parsed via `match`, with **exhaustive match + `typing.assert_never`** verified at least once in tests so a new variant fails a test, not a run. Existing members: `InterruptVerdict`/`CompletenessVerdict` (ticket 3), `DeathPlan`/`EndpointDecision` (tickets 5/9), `SaveResult`/`SettingsStatus` (ticket 8). New decision-shaped data follows this shape from the moment it's written — no retrofitting pass needed.
*Origin: 2026-10-20 standards decision; these types already follow the shape ad hoc across tickets 3–9.*

### B4. Reviewer checklist additions (every round, starting ticket 10)
On top of the existing two-axes + A1–A8 checks, a reviewer must now:
1. **Re-derive the fix's own math/state, not just check that the finding is addressed** (two rounds in PRs #5/#8 caught fixes that inverted the bug: spawn-forever, whole-sum-dpr).
2. Confirm **schema types exist at every new trust boundary** the diff introduces (B2) and none crept into an inner loop.
3. Confirm new decision-shaped data is a **tagged union with exhaustiveness evidence** (B3).
4. Check mypy's **strictness level** for any touched module didn't drop (B1) — until ticket 17 lands the gate, this is a read-the-config check, not a run.
5. **Docstring parity grep + hermeticity grep stay.** (A6/A2 — they catch the most.)

---

## B+. Crash-early, state machines, maintainability, dependencies (2026-10-20, second wave)

### B5. Bad logic crashes; bad data degrades
The **complement of A3**, and the Pragmatic Programmer's crash-early half. For every failure site, the design decides which side it's on:

- **Data/external** failures — corrupt file, dead transport, garbage wire frame, unreadable profile — are A3: degrade with a labelled reason, never raise into app paths, never fabricate.
- **Programmer/logic** violations — an impossible state transition, a broken internal invariant, a violated pre/postcondition of an internal call, a `match` reaching a case that "can't happen" outside the exhaustiveness proof — **crash immediately**. No defensive `try/except` around logic that is supposed to be correct, no fallback that hides a bug, no swallowing. A guard clause or assertion at a logic seam is *correct code*, not noise.

If "is this data or logic?" feels unanswerable at a site, the state machine there is wrong — fix the model, not the guard.
*Origin: 2026-10-20 user directive; A4 (constructor-misuse `ValueError` only) is the oldest shard of this rule in the repo.*

### B6. Explicit finite state machines where applicable
Any subsystem with modes or life-cycle stages holds its states as **explicit algebraic values** (per B3) with **one pure transition function** — `reduce(state, event, now) -> state`, no side effects inside transitions, side effects applied by the caller after the reduce returns. Impossible state combinations are made *unrepresentable by types*, not prevented at runtime by scattered booleans checked in six places. Existing in-repo exemplars: the HUD `(state, event, now)` reducer and the endpointing controller's fire-once state machine.
*Origin: 2026-10-20 user directive; both exemplars predate the rule and shaped it.*

### B7. Code explains itself; comments carry why, never what
Maintainability comes from clear naming, small pure modules, and orthogonal seams — **not from comment volume**. Unclear code is *rewritten*, not annotated. Comments state only non-obvious *why*: decision ties (ADR/ticket references), units, traps discovered the hard way. They never narrate what the next line does. Docstrings remain the behavior contract (A6) — this rule is about not compensating for muddy *code* with prose.
*Origin: 2026-10-20 user directive, consistent with A6 and the orthogonality tie-break in A8.*

### B8. Dependencies: in-house when non-tedious
Hand-roll what a strong engineer can hold in one head and own completely: decision logic, small state machines, well-defined small grammars (the EWMH/`wmctrl` parsers), policy tables. Reach for a dependency where *tedium* dominates and hand-correctness-by-review can't be had for free: HTTP/TLS stacks, JSON codec machinery, SQLite, cryptography, realtime DSP, broad schema-validation tooling.

Concretely for the hackathon window: a dependency **wins by default over a tedious in-house build** — ship first; revisiting any specific dependency with an in-house replacement is a post-hackathon decision made with data. Two hard lines survive regardless: never hand-roll cryptography or security-critical parsing, and any dependency added must fit B1 (typed, mypy-clean).
*Origin: 2026-10-20 user directive; A2's hermetic-seam style is what makes an in-house swap *possible* later (every seam is a boundary).*

---

## C. What this doc is not

- Not a style guide (formatter/lint settings do that).
- Not claims about UI (HUD) or Rust: Rust already has serde=B2-for-free and exhaustive matches=B3-for-free; refer to the ticket in question for shell-side specifics.
- Not permission to re-litigate ADRs — settled decisions stay settled (`docs/adr/`), and this file links rather than restates them.
