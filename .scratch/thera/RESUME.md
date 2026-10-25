# Agent resume sheet (2026-10-25 refresh)

Supersedes the 2026-10-19 board. **Milestone 1 (tickets 10–17) is complete:**
`integration/milestone-1` (all squash-merges + final-review fixes) went through
PR #13 and squash-merged to `main` as `8ec0768` on 2026-10-25, verified:
**919 backend pytest · 55 node · mypy green (74 files) · `contracts.py` 0-line
diff · CI green across `backend` (pytest+mypy), `desktop` (node test glob on
Node 22), and `rust` (cargo check --all-targets + cargo test, the first real
Rust CI this repo has had)**. Delta-review GO with three non-blocking notes:
controller-lock re-entry is a documented-but-unenforced invariant (carry into
the composition-root ticket); the review's cosmetic residues were folded.

Next: tickets 18 (real composition root / booted app) and 19 (voice capture
front-end + first-run runbook) for the "runnable application" goal, then
milestone 2 (mypy tests ratchet, remaining B2 schema boundaries, real
streaming STT partials, measured classifier latency once keys exist).

## Board (verified at the 2026-10-25 tip)

- **backend pytest: 919 green** (882 at integration tip + review fixes) ·
  **node --test: 55 green** · **mypy: clean (74 files)** ·
  **`git diff integration/milestone-1 -- backend/thera/contracts.py`: 0 lines**
  (FROZEN held through every fix commit).
- **Rust gate now exists:** H-C added a `rust` CI job (`cargo check
  --all-targets` + `cargo test`, packed with the GTK dev headers); local
  `cargo test` still cannot link without those headers on this box.

## Merged (integration branch flow, tickets 10–17)

| Ticket | One-liner |
|---|---|
| 10 — Barge-in | Interrupt FSM + classifier loop behind `Executor` checks; steer replans, enqueue feeds the queue; every decision lands under one controller lock (H-A fix keeps the effect application inside that hold) |
| 11 — Deferred queue | Idle/execute draining + HUD emit; honest `last_outcome` seam (M-A) and cancel-everything-only voice grammar (L-2) |
| 12 — Memory search | Keyword/FTS5 retrieval (no vector — named follow-up, T-4 addenda); implicit-trigger decide injected into Tier-1 prompt |
| 13 — AT-SPI2 grounding | Real pyatspi tree reader with deadline+node-budget bounded walk (M-B closes the `_children` enumeration hole) |
| 14 — Vision gate | Decision/tool seams + HUD indicator/popup; real capture still a named pending |
| 15 — Chat log | Tagged-union chat records via `chat-event` frames; every-path-verdict claim now true in code (L-8) |
| 16 — Pre-warm + X11 | Persistent X11 pool + CDP warm service; default spawn fallback unwired (composition root pending) |
| 17 — Schema + mypy | ADR-0008, mypy gate, exhaustiveness proofs, classifier answer-map conversion; `tests.*` carve-out documented as landing ratchet (M-C) |

## Honest pending (milestone 2)

1. **No composition root:** `Pipeline(warm=None)` / `LinuxController(x11=None)`
   defaults; shell/sidecar must opt in (`WarmService(CdpWarmup())`,
   `build_default_x11_pool()`).
2. **No real audio/STT tap:** capture/streaming seams are faked; Parakeet is
   wired at the contract level only.
3. **Live desktop verification pending:** Chrome/EWMH/XTEST/pyatspi/vision
   capture all code-path-verified only (no display session here).
4. **Keys:** `TYPESAFE_API_KEY` and `NEBIUS_API_KEY` absent — real Tier-1/2
   legs + classifier probe blocked on them; ADR-0007 still has an
   Open-until-probed clause.
5. **`bash -c` grandchild processes can outlive an abort** (step kill does not
   span children spawned by grandchildren).
6. **Remaining ADR-0008 boundary conversions** (settings/profile/episodes/CDP
   replies) per the one-boundary-per-PR ratchet; `tests.*`
   `check_untyped_defs` flip in milestone 2 (ADR-0008 §3).
7. **Deictic resolution caller** not wired (ticket 12 addendum).

## Known-late items (tracked, not blockers — re-verify after further merges)

- CapabilityStore._save still `~/.thera/…/.tmp`-shared-name tear (same as PR #3's review note; not worth churn yet).

## Merged (earlier board — tickets 0–9, per-ticket reviewer curves)

| Ticket | PR | Squash commit | Notes |
|---|---|---|---|
| 0+1 — Contracts + vertical slice | #1 | `7b9e4de` | Milestone-1 tickets published |
| 4 — PC Profile | #2 | `8750353` | 3 reviewer rounds (6 → 3 → 2 → none) |
| 5 — Memory store | #3 | `9f8bef6` | 2 reviewer rounds → clean |
| 5→4 bookkeeping | #4 | `77a3069` | Docs-only status chore |
| 2 — Tauri shell | #5 | `0aaf676` | 3 reviewer rounds (7 → 1 → clean). Build verified headless: cargo 17 / node 29 / pytest 189. GUI-runtime visuals code-path-verified only (no display here). |
| RESUME refresh | #6 | `bdf9dbc` | Docs-only |
| **3 — Classifier client** | #7 | `0a1d0b2` | Survey `docs/research/intent-classifier-options.md` + **ADR-0007 candidate**: **Jev (TypeSafe) `jev-latest`** pinned to `jev-1.13.0` (fallback: Groq `openai/gpt-oss-20b` strict JSON). `JevClassifierClient` behind the frozen contract; packed `evaluate()` = both jobs in one POST; degradation everywhere. 228→234 after fold. Reviewer curve 4 → clean. **Open: real `TYPESAFE_API_KEY` (Jev is early-access/waitlist) → run `backend/scripts/classifier_probe.py` for p50/p99, then flip ADR-0007 to Accepted.** |
| **6 — Grounding resolver** | #8 | `a087421` | Real `Accessibility.getFullAXTree` (not a JS shim); `_box_model` splits `nodeId` vs `backendNodeId` per CDP schema; viewport-CSS-px → screen-px conversion = **whole-sum × dpr** (`(screenX+chrome+css)*dpr`), page-zoom fold-in documented; corrupt EWMH/CDP geometry claims nothing; `websocket-client>=1.7` declared + loud degradation; capability-first ordering + corrupt-source-degrades + live-resolution-no-cache all pinned by tests; ADR-0006 addendum (EWMH exempt from canvas-profile skip). 319 after both implement rounds. Reviewer curve 12 → 3 → GO. Reviewer round-2 caught MY OWN round-1 fix being dimensionally wrong (single-term dpr) — trust the fresh-eyes loop. |
| **7 — OSController expansion** | #9 | `52fc3e4` | `policy.py` deny-by-default `bash`: `shlex.split` head must be allow-listed **bare token** (no `/ \ =`) → assignment-prefix bypass dead (`X=/bin/echo id` was HIGH-verified as actually executing), no path-qualified heads, NUL/control denied, interpreter/forwarder entries rejected at construction; `PATH` sanitized bash-only (`SAFE_BASH_PATH`), `BASH_ENV/ENV/CDPATH/LD_PRELOAD/LD_AUDIT` dropped, planted-binary + ambient-PATH routes closed; option-lookalike data (`--clearmodifiers`, `-l`) rejected as args-not-flags; `gui_click` via injectable GroundingResolver, resolver output passed verbatim; **`EscalationHook`/`on_escalation` = the Tier-2 seam** (milestone-1 = record+report only). 435 after all folds. Reviewer curve 4 → GO(3 LOW advisories folded) → GO + BASH_ENV folded → merged. |

## Housekeeping (2026-10-19)

- `feat/ticket-05-memory-store` local branch pre-squash-safe (delete if it lingers).
- Standing merge authority in force (`docs/agents/agent-workflow.md` rule 4): squash-merge on reviewer greenlight or spiral.
- Per-driver 2026-10-19 session: all subagents are **`opencode/deepseek-v4.1-flash-free`** (implementer + reviewer), per the user's standing directive.

## Delegated pipeline (deepseek v4.1 flash for both roles now)

1. **Implementer subagent (deepseek)**: checkout branch, TDD at pre-agreed seams, full suite, self-review of `git diff main...HEAD`, commit before stopping.
2. **Fresh reviewer subagent (deepseek)**: full-diff two-axis review (Standards + Spec) with `file:line` + severity per finding, frozen-contract check mandatory, then fix → delta re-review rounds until **GO**.
3. Driver re-runs the full suite itself on every tip change (variant-count counted test suites drift, so re-run, don't trust reports), opens the PR, squash-merges on reviewer greenlight per standing authority.
4. One ticket at a time; keep the merge-curve field in the PR body tied to real rounds (PRs #7/#8/#9 show the honest reviewer catches).
