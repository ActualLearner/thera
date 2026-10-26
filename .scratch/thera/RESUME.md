# Agent resume sheet (2026-10-26 refresh)

Supersedes the 2026-10-25 board. **The "runnable app" milestone (tickets 18–19)
is complete:** PR #15 squash-merged to `main` as `c84fdb3`, verified at the tip:
**973 backend pytest (0 skips — CI installs the `[audio]` extra +
`libportaudio2` so capture tests execute) · 55 node · mypy clean (79 files) ·
`contracts.py` 0-line diff at the merge · CI green across `backend`, `desktop`,
and `rust`.**

Only `main` exists — the integration branch and all ticket worktrees/branches
are deleted, `remote prune` done, working tree clean. Closing adversarial
review: **GO, zero HIGHs** (2 MED + 4 LOW, all folded pre-merge).

## Merged (runnable-app, PR #15)

| Ticket | One-liner |
|---|---|
| 18 — Composition root | Real boot: `backend/thera/composition.py` + real sidecar entry `backend/scripts/thera_backend.py`; `smoke_boot.py` in-process E2E; abort → real process kill; stdin protocol loop; warm/X11 wired but behind `prewarm_cdp`/`native_x11` (default off); no-key → honest degraded agrees-with-floor classifier; `src-tauri/binaries/thera-backend-*` placeholder now execs the real entry (zero Rust diff) |
| 19 — Voice capture + runbook | `backend/thera/audio/capture.py` (`sounddevice` + `webrtcvad-wheels` in `[audio]` extra); `voice_capture` settings flag default False with labelled degradation; `docs/runbook-first-run.md` — 9-step try-it checklist in §4 |

Pre-runnable-app board (milestone-1 tickets 10–17, `8ec0768` / PR #13; earlier
tickets 0–9) is in git history — see the prior RESUME sheets if needed. Ticket
one-liners live in `.scratch/thera/issues/`.

## Honest pending (milestone 2 — backlog)

1. **Real streaming Parakeet STT partials** — voice turns currently end
   `stopped` "Parakeet not implemented"; never fake transcripts.
2. **Classifier p50/p99 probe** once the user's `TYPESAFE_API_KEY` exists
   (`backend/scripts/classifier_probe.py`); ADR-0007 still has an
   Open-until-probed clause.
3. **mypy `tests.*` ratchet** — 71 known errors, ADR-0008 §3 carve-out.
4. **Remaining ADR-0008 (B2) msgspec boundaries** — settings/profile/
   episodes/CDP (only the classifier answer map is done).
5. **`pc_profile.json.tmp` fixed-name tear** — slotted fix exists but was
   never executed (CapabilityStore `_save`).
6. **Deictic-resolution caller not wired** (ticket 12 addendum).
7. **`bash -c` grandchild processes can outlive an abort** (step kill does not
   span children spawned by grandchildren).
8. **Live desktop verification pending** — Chrome/EWMH/XTEST/pyatspi/vision
   capture are code-path-verified only; open-failure paths are the only ones
   that ran live on this box.
9. Longer-horizon backlog candidates (not sliced): Tier-2 repair leg,
   retry-table fallback, speculative execution. `web_search`/Tavily is
   **rejected** (2026-10-24) — see `milestone-2-backlog.md`.

## Next actions

1. **HITL tail:** the user runs `docs/runbook-first-run.md` §1–§4 (the 9-step
   checklist) manually — not yet done. Deviations become fix tickets via the
   implement-spec flow. Assume the current runbook text is correct (stale
   §4 wording was already replaced post-review).
2. Slice milestone-2 tickets from the backlog above (likely first: B2
   boundaries + the `pc_profile.json.tmp` tear, both small and keyless).

## Standing rules (unchanged)

- All subagents: **`opencode/glm-5.3-flash-free`** (user directive
  2026-10-25; supersedes the earlier deepseek directive).
- Never push `main` directly — PR + squash-merge via
  `gh api -X PUT repos/…/pulls/N/merge -f merge_method=squash`
  (`gh pr merge`/`gh pr edit` hit a projectCards GraphQL deprecation bug).
- `contracts.py` is FROZEN: 0-line diff at every merge, verified every time.
- Flow: implement-spec — integration branch, per-ticket worktree+branch of
  `integration/*`, TDD, driver runs the full suites itself on every tip
  change (re-run, don't trust reports), final adversarial review with probes,
  cleanup worktrees + `git branch -D` after (squash topology means branches
  aren't auto-merged).
- Deadline: **2026-10-30** — same-working-day merge on reviewer GO.

## Environment gotchas

- `node --test` must run from **repo root** (tests in root `test/`, CI pins
  Node 22; local box has Node 24 — run `node --test test/*.test.mjs`).
- Local verify: `git fetch && git reset --hard origin/main` first; backend
  venv at `backend/.venv` (`.venv/bin/python -m pytest|mypy` from `backend/`).
- No `TYPESAFE_API_KEY`/`NEBIUS_API_KEY` provisioned on this box; **voice
  capture degrades by `no-device`** (PortAudio lib absent). Keys are
  **env-only** — no `.env` auto-loader despite `.env.example`.
- Network blips have killed subagents before; on recovery check the worktree
  exists + `git status/log` before re-dispatching — resume, not restart.
- Keep shell one-liners simple (chained functions/parens can bash-error).
