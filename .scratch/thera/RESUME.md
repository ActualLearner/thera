# Agent resume sheet (2026-11-07 refresh — v3 approved, console + memory + settings merged)

Supersedes the 2026-10-30 board. **The Nebius × NVIDIA hackathon is dropped.**
Thera is now a general product: an ambient, voice-driven Linux desktop companion.
The deadline is gone; the honesty rules and the merge/verification discipline stay.

Current state: **v3 mockups approved 2026-10-30.** The frontend is being ported on
`integration/hud-v3` (local, not pushed) as tickets 24–29. Ticket 24 (console
surface) is merged as `b598448`; ticket 25 (memory page) is merged as `d6df9de`;
ticket 27 (BYOK key store) is merged as `eabbb30` (built first because ticket 26's
Connect path depends on it); ticket 26 (Settings + BYOK UI) is merged as `d09cb06`;
ticket 29 (chip) as `22b5eb2`; ticket 28 (first-run) as `8c89666`.
Code-review fixes across the whole v3 branch are folded in `d9488c2`.

## Design pivot (2026-10-29)

- Frontend rebuilt mockups-first in `docs/design/` (untracked, so iteration is cheap).
- v3 answered the seven review points: eyebrows and page ledes deleted, page height
  locked (900/900, no scrollbar shift), sidebar active state full-bleed, chat replaced
  with an agent transcript (`❯` prompt line + indented run cards, no bubbles), queue
  moved from a right rail to a capped stack above the composer (three rows, then it
  scrolls), composer rebuilt as one card whose primary action is `Queue` while running
  and `Send` when idle, with `Alt+M` to interrupt and send the first queued goal.
- `docs/design/anti-ai-tells.md` — 124-item checklist, sources, and what v3 changed.
- `docs/design/README.md` — v3 implementation spec (shell, tokens, transcript anatomy,
  queue/composer, BYOK keys, honesty rules, states, review hooks, verification).
- **BYOK in the mockups:** three keys, one per leg; stored in `~/.thera/keys.json`
  (mode 0600), never in `settings.json` or the log; env overrides stored with the source
  shown; `untested` until a probe; Connect/Replace/Test/Remove per leg; absent legs name
  their consequence and the head/rail/key count all agree.
- Verified: all six pages 200, tag balance + `node --check` clean, document 900/900,
  memory/first-run 0px inner overflow, 91 interaction checks pass (55 core + 36 BYOK),
  dark/light and 1440/900/420 screenshots.
- **Approved 2026-10-30.** Ported into `src/hud/` on `integration/hud-v3`; the
  keyless backlog was re-sliced as tickets 24–29.

## v3 frontend (tickets 24–29) — on `integration/hud-v3`

Ticket files in `.scratch/thera/issues/` are the status truth.

| Ticket | State |
|---|---|
| 24 — console surface | **merged** `b598448` (squash of `9e803fc`): tokens, shell, transcript turns + run cards, capped queue, Queue/Send composer, Alt+M/Stop interrupt end to end, 1280×860 window. Provider block, mic toggle and Memory/Settings rows deferred because their shell commands do not exist yet — each gap is named in the ticket. |
| 25 — memory page | **merged** `d6df9de` (squash of `4d29f3d`): backend-owned episode log (`episodes` command → `memory_frame` → `memory-event`), real rows only, derived outcome tags, unavailable vs empty as different states, skipped rows named, 200-row page with the full store total, machine profile card (no dead Rescan), live search + dialog. |
| 26 — settings + BYOK UI | **merged** `d09cb06` (squash of `7e2c500`): Settings page in the v3 shell, six sections + sticky index; per-leg key rows (`live`/`fallback`/`untested`/`rejected`/`unreachable`/`absent`/`testing…`) fed by ticket 27's `keys` frame, with real `keys_set`/`keys_probe`/`keys_remove` actions and honest 10s unconfirmed probes; `settings`/`settings_set` commands + `settings` frame (values, boot snapshot, store status, last save, real paths); boot-only `applies next launch` only for a stored difference, stored-only `stored · not wired`; Vision saved behind a disclosure and never claims capture; copy-path Data rows with the frame's real mode; Settings nav row on all three pages. |
| 27 — BYOK backend (keys file 0600, env-wins) | **merged** `eabbb30` (squash of `2bccca5`): `thera.keys` store/resolve/probe, boot resolution for all three legs, `keys_*` sidecar commands → `keys` frame (`keys-event`) with path/store/source/mask/last-probe and separate legs-up `count` + file `stored` count; a successful set/remove hot-swaps the live STT, planner, endpointing accelerator and barge-in classifier (next turn, no restart); failed/no-op writes swap nothing; key changes and in-flight probes cannot leave a stale `ok`; Rust `SecretKey` redacts Debug and the four Tauri commands sit behind the shared guard. |
| 28 — first-run | **merged** `8c89666` (squash of `88441e2`): Rust-owned marker at `~/.thera/first-run.json` (regular-file presence, atomic 0600, `THERA_FIRST_RUN_PATH` override), console gate that fails open on status errors and never redirects in demo, and the setup page over the real `settings`/`keys` frames (Voice write tagged `applies next launch`, Memory path + copy, Provider `Connect`/`Manage in Settings`). The `Ctrl+Space` dock hint appears only when `chip_status.registered` is true. |
| 29 — chip window | **merged** `22b5eb2` (squash of `46137e7`): frameless 380×84 always-on-top chip as a second `hud-event` view (idle/listening/executing/goal), global `Ctrl+Space` via `tauri-plugin-global-shortcut` with the refusal surfaced and the hint removed, composer growth via `chip_set_composer` + real `hud_invoke`, console `Esc` → `hud_to_chip`. Chip is hidden until setup completes; pre-setup `Ctrl+Space` opens the console. Mic deferred (no live mic-toggle command); recorded in the ticket. |

Verified at `b598448` (ticket 24): 110 node · 1039 pytest (1 environment skip) ·
21 cargo · mypy clean · `contracts.py` 0-line.

Verified at `d6df9de` (ticket 25): 156 node · 1052 pytest (1 environment skip) ·
23 cargo · mypy clean · `contracts.py` 0-line. Adversarial review returned
REQUEST CHANGES on one honesty hole (a readable store whose rows could not be
decoded rendered as "no episodes yet"); the fix separates `skipped` rows from a
read failure and labels both, with backend + view-model + DOM tests. Every nit
folded before the squash.

Verified at `eabbb30` (ticket 27): 156 node · 1132 pytest (1 environment skip,
`test_capture.py:408`) · 29 cargo · mypy clean · `contracts.py` 0-line. Driver
review before merge found and fixed: stale probe green after a key replace
(now invalidated on change and discarded if the probe finishes after a swap),
`KeysChanged` claiming a change on a refused write, an in-flight probe race,
the post-replace chmod false-negative, endpointing left on the old classifier,
and a stray `uv.lock` swept in by `git add -A` (removed before the squash).

Verified at `d09cb06` (ticket 26): 211 node · 1142 pytest (1 environment skip,
`test_capture.py:408`) · 32 cargo · mypy clean · `contracts.py` 0-line.
Adversarial review returned SHIP with three should-fix items, all folded before
the squash: an invalid settings value/unknown field was echoed into the log and
page reason (a pasted key could leak; now the value/name is never echoed), an
unrelated settings frame cleared another field's 10s confirmation timer (now
only the confirmed field is released), and a probe/save with no answer stayed
`testing…` forever (now a labelled 10s not-confirmed state keeps the last real
result). Nits also folded: unknown probe status no longer coerced to
`unreachable`, a non-`ok`/`missing` store status is unavailable rather than
clean, a live shell bridge beats `?demo=1`, and the keys footnote is policy
phrasing. Headless 1280×860 dark/light/absent/rejected/connect/remove shots
checked; `[hidden]{display:none!important}` now makes deferred controls truly
absent.

Verified at `d9488c2` (tickets 24–29 + code-review fixes): 271 node · 1143
pytest (1 environment skip, `test_capture.py:408`) · 44 cargo · mypy clean ·
`contracts.py` 0-line. Standards + Spec review findings folded: the first-run
marker counts only a regular file, temp names are unique per write, and a
directory never completes setup; the chip stays hidden before setup and
`Ctrl+Space` opens the console until the marker exists; a verified
`first_run_complete` reveals the chip; the chip composer caption/dot are teal
while executing/goal and amber only while listening; the setup dock promises
`Ctrl+Space` only when `chip_status.registered`; probe exceptions are redacted
like response text (A6); `ProbeStatus` is a closed enum with `.value` at the
frame; `HttpGet` returns the typed response protocol; `keys.json` is parsed and
written through an msgspec schema; `EpisodeStats` is a dataclass across the
memory→composition seam. Deferred and recorded, not hidden: the chip mic (no
live mic-toggle command), the ticket-17 hand-parsed IPC commands, and
page-local DRY in the theme/bridge helpers.

## Milestone 2 (tickets 21–23) — merged before the pivot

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

1. **Ticket 28 (first-run page)** — branch from `integration/hud-v3`; same
   per-ticket worktree, TDD, full-suite re-runs, adversarial review, one
   implementer for fixes, cleanup after the squash.
2. Then 29 (chip window).
3. Live-key probes once `DEEPGRAM_API_KEY` / `GROQ_API_KEY` land;
   `classifier_probe.py --provider groq` p50/p99, then ADR-0007
   Open→Accepted.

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
- No hackathon deadline. Same-working-day merge on reviewer GO still applies.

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
- Keys are **env or `~/.thera/keys.json`** (ticket 27): env wins, the file is
  `0600`/atomic, and there is still no `.env` loader despite
  `.env.example` (as of 07dffb6).
- Keep shell one-liners simple (no chained functions/parens).
