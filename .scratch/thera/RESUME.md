# Resume note

Ticket [31](issues/31-finish-1.0.md) holds the plan. This note says where the work stands.
Everything older (hackathon milestones, tickets 00–30) is in git history.

## Now

- Worktree: `.claude/worktrees/finish`. Slices 32–35 are PRs into `integration/v1`; slice 36
  brings that branch to `main`.
- Done: 31 (environment, on `main`), 32 (backend).
- Next: 33 (window and chip), then 34 (shell and release build), 35 (docs), 36 (release).
- The backend speaks the messages in `backend/thera/protocol.py`. Until 33 and 34 are in, the
  window and the shell on `integration/v1` still speak the old ones, so the app does not run.

## How to test without touching the owner's desktop

`scripts/virtual-desktop <command>` runs anything on a throwaway desktop with its own HOME and
D-Bus session. `scripts/check desktop` uses it.

## Real API calls so far

- Groq: 3 plans (made-up desktop), 1 list of models.
- Deepgram: 1 list of projects.
