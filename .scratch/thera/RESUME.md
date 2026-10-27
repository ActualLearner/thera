# Agent resume sheet (2026-10-27 refresh — milestone 2 merged)

Supersedes the 2026-10-26 board. **Milestone 2 (tickets 21–23) is complete:**
`integration/milestone-2` (21 + 22 + 23 with per-ticket fix rounds) went
through PR #18 and squash-merged to `main` as `07dffb6`, verified at the tip:
**1037 backend pytest (1 skip — the environment-designed `test_capture.py:406`
skip, which executes in CI) · 70 node · 20 cargo · mypy clean (85 files) ·
`contracts.py` 0-line diff through every merge · final whole-tree adversarial
review GO (3 doc-polish nits folded by the driver).** Stand-alone
`fix(ticket-20)` PR #17 (`a4d76fc`) landed between this and the runnable-app
milestone — the dev sidecar stand-in's repo-root resolution broken by
`tauri dev`'s target-dir copy (user's first manual runbook run caught it).

## Merged (milestone 2, PR #18)

| Ticket | One-liner |
|---|---|
| 21 — HUD typed-goal input | HUD footer input + send, Rust `BackendCommand::Invoke`/`hud_invoke` → backend stdin `{"type":"invoke","goal":…}`; pure input FSM; liveness-driven (no polling); honest errors; 70 node incl. 16 new |
| 22 — Deepgram streaming STT | `DeepgramStreamingTransport` behind the frozen `STTTransport` seam (webhook-client reuse, zero new deps), `DEEPGRAM_API_KEY`-first selection, honest both-legs no-key stop, `stt_probe.py`, Error-frame labelling, finals-concat (multi-final turns no longer drop speech), `DEEPGRAM_STT_*` overrides |
| 23 — Groq fallback classifier | `GroqClassifierClient` behind the frozen seam — one strict-schema POST, both verdicts (`openai/gpt-oss-20b`), TypeSafe→Groq→floor selection with `classifier_api_key=""` pin, floor line byte-identical, `classifier_probe.py --provider`, ADR-0007 addendum |
| — | Research: `docs/research/free-provider-options-2026-10-26.md` (user directive: free-API-key options; Deepgram + Groq selected, Gemini Live / NVIDIA NIM named runner-ups; Tavily rejected earlier) |

Pre-milestone-2 board (tickets 0–19) lives in git history + prior RESUMEs;
ticket files in `.scratch/thera/issues/` are status truth.

## Honest pending (post-milestone 2)

1. **Live keys** — user signups in progress: `GROQ_API_KEY` (Groq free tier)
   + `DEEPGRAM_API_KEY` (Deepgram $200 free credit, never expires); then
   `stt_probe.py` live mic leg + `classifier_probe.py --provider groq`
   p50/p99, and ADR-0007 flips Open→Accepted after the probe; `NEBIUS_API_KEY`
   still pending Nebius's reply (Tier-1 planning stays honestly stopped
   without it).
2. **mypy `tests.*` ratchet** — ADR-0008 §3 carve-out (71 known errors).
3. **Remaining B2 msgspec boundaries** — settings/profile/episodes/CDP
   (classifier answer-map + STT vendor frames now done).
4. **`pc_profile.json.tmp` fixed-name tear** — slotted fix exists, never
   executed.
5. **Deictic-resolution caller** not wired (ticket 12 addendum).
6. **`bash -c` grandchild abort-span** (step kill does not span grandchildren).
7. **Partials consumers** — the transport streams partials honestly but the
   voice turn acts on the committed final; an endpointing/cheap-dash consumer
   of partials is a named future slice (ticket-22 docstrings).
8. Longer-horizon: Tier-2 repair leg, retry-table fallback, speculative
   execution (see `milestone-2-backlog.md`; web_search still rejected).

## Next actions

1. User's runbook Result/Notes tail (steps 1–4 headless done? fold
   deviations), then live-key probes once signups land.
2. Slice the small keyless backlog items (3–6 above) as tickets 24+.

## Standing rules (unchanged)

- All subagents: **`opencode/glm-5.3-flash-free`** (user directive
  2026-10-25; supersedes the earlier deepseek directive).
- Never push `main` directly — PR + squash-merge via
  `gh api -X PUT repos/…/pulls/N/merge -f merge_method=squash`.
- `contracts.py` is FROZEN: 0-line diff at every merge, verified every time.
- Flow: integration branch, per-ticket worktree+branch, TDD, driver runs the
  full suites itself on every tip change (re-run, don't trust reports),
  fresh-eyes adversarial review, fixes via ONE implementer, cleanup
  worktrees + `git branch -D` after (squash topology means branches aren't
  auto-merged; amended commits change the merge base — prefer applying fix
  rounds as `git diff <original> <amended>` patches).
- Deadline: **2026-10-30** — same-working-day merge on reviewer GO.

## Environment gotchas

- `node --test` must run from **repo root** (`node --test test/*.test.mjs`;
  CI pins Node 22; local box is Node 24 — counts match on both).
- Local verify: `git fetch && git reset --hard origin/main` first; venv at
  `backend/.venv` — run pytest/mypy WITH `backend/` as cwd (mypy from repo
  root mis-resolves `files = ["thera","tests"]` and errors "Missing target").
- The driver's box now has `libportaudio2` + webkit2gtk-4.1 dev headers
  (user installed them) — `test_capture.py:406` skips locally by design
  once PortAudio imports; it executes in CI.
- GUI: launch `PATH="$HOME/.cargo/bin:$PATH" npm run tauri dev` (stale rust
  1.75 at `~/.local/bin` shadows rustup 1.99.1) with `PORT=5173 npm run serve &`.
- Keys are **env-only** (`.env.example` documents all of them as of
  07dffb6 — no loader despite the example).
- Keep shell one-liners simple (no chained functions/parens).
