# AGENTS.md

Thera turns a typed or spoken goal into actions on a Linux desktop. A Rust shell in `src-tauri/`, a
Preact window in `src/`, and a Python backend in `backend/thera` that plans a goal with a hosted
model and carries it out.

## Start

Work in a worktree cut from `origin/main`; the main checkout holds the user's own changes.

```bash
git worktree add -b <type>/<slug> .claude/worktrees/<slug> origin/main
cd .claude/worktrees/<slug> && scripts/setup
```

Read `docs/ARCHITECTURE.md` before changing code. `docs/README.md` maps the rest: standards,
design, decisions, maintenance and releases. Words: `GLOSSARY.md`. Open work: `.scratch/thera/`.

## Verify

`scripts/check` runs exactly what CI runs. Done means its last line is `RESULT: PASS`; paste the
output in the PR. While iterating, run one part: `scripts/check backend -k planner`.

Look at visible changes in light and dark. `docs/design/README.md` says how.

## Rules

- **Thera controls a real desktop, and the user is sitting at it.** Run the app, or anything that
  sends keys or moves windows, through `scripts/virtual-desktop <command>`.
- **The policy is the security boundary.** A plan is a stranger's text until `policy.py` has
  admitted it. Read ADR-0012 before touching `policy.py`, `moves.py` or an approval.
- Tests make zero calls to Groq or Deepgram. `.env` holds the user's real keys, and the accounts are
  free ones with daily limits: a live call is a decision, not a test.
- One ticket, one branch, one PR. A bug fix starts with a failing test.
- A change that makes a document wrong corrects it in the same PR.
