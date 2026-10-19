# Agent resume sheet (2026-10-19 refresh)

Supersedes the 2026-10-17 board. All verified at `main` = `52fc3e4` — **435 backend pytest green · node --test 29 · Rust covered by CI** (local `cargo test` links fail on missing GTK dev headers this session's env; CI's `desktop` job owns the Rust suite).

## Merged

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

## In progress / WIP branches (unmerged)

| Ticket | Branch | State |
|---|---|---|
| 8 — Settings | (not started) | next ticket. See `.scratch/thera/issues/08-settings.md`. Blocked by 00 only. Dependable seams: ticket 04's PC-Profile rescan, ticket 02's settings surface. |

## Known-late items (tracked, not blockers — re-verify after further merges)

- Real-Chrome / real-wmctrl / real-xdotool verification pending a desktop session (ticket 06 + 07 grounders); headless tests pin decision seams instead (no fake passes).
- `NEBIUS_API_KEY` + `TYPESAFE_API_KEY` both absent — Tier-1/2 real legs + classifier p50/p99 blocked on them; hermetic tests + honest degradation in place.
- `CapabilityStore._save` still `~/.thera/…/.tmp`-shared-name tear (same as PR #3's review note; not worth churn yet).

## Housekeeping (2026-10-19)

- `feat/ticket-05-memory-store` local branch pre-squash-safe (delete if it lingers).
- Standing merge authority in force (`docs/agents/agent-workflow.md` rule 4): squash-merge on reviewer greenlight or spiral.
- Per-driver 2026-10-19 session: all subagents are **`opencode/deepseek-v4.1-flash-free`** (implementer + reviewer), per the user's standing directive.

## Delegated pipeline (deepseek v4.1 flash for both roles now)

1. **Implementer subagent (deepseek)**: checkout branch, TDD at pre-agreed seams, full suite, self-review of `git diff main...HEAD`, commit before stopping.
2. **Fresh reviewer subagent (deepseek)**: full-diff two-axis review (Standards + Spec) with `file:line` + severity per finding, frozen-contract check mandatory, then fix → delta re-review rounds until **GO**.
3. Driver re-runs the full suite itself on every tip change (variant-count counted test suites drift, so re-run, don't trust reports), opens the PR, squash-merges on reviewer greenlight per standing authority.
4. One ticket at a time; keep the merge-curve field in the PR body tied to real rounds (PRs #7/#8/#9 show the honest reviewer catches).
