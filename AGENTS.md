# AGENTS.md

Thera is a push-to-talk assistant for the Linux desktop. A Tauri shell in `src-tauri/`, a
window in `src/`, and a Python backend in `backend/thera` that plans a goal with a hosted
model and carries it out. Vocabulary: `CONTEXT.md`. Where the work stands:
`.scratch/thera/RESUME.md`.

## Start

Work in a worktree cut from `origin/main`; the main checkout holds the user's own changes.

```bash
git worktree add -b <type>/<slug> .claude/worktrees/<slug> origin/main
cd .claude/worktrees/<slug> && scripts/setup
```

## Verify

`scripts/check` runs exactly what CI runs. Done means its last line is `RESULT: PASS`; paste
the output in the PR. While iterating, run one part: `scripts/check backend -k planner`.

## Rules

- **Thera controls a real desktop, and the user is sitting at it.** Run the app, or anything
  that sends keys or moves windows, through `scripts/virtual-desktop <command>`.
- Tests make zero calls to Groq or Deepgram. `.env` holds the user's real keys, and the
  accounts are free ones with daily limits: a live call is a decision, not a test.
- One ticket, one branch, one PR. A bug fix starts with a failing test.
- Every `noqa`, `type: ignore`, `eslint-disable` or `allow` states its reason.
