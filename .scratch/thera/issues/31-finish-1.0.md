# 31: Finish Thera 1.0

Status: in progress
Started: 2026-12-25. The resume note is [`../RESUME.md`](../RESUME.md).

## Stock take (2026-12-25)

`main` now holds everything from `integration/hud-v3` (PR #20). Branch `work/free-planner`
is byte-identical to it, `integration/milestone-2` went in with PR #18. The worktrees of
`work/calm-console` and `work/live-voice` lived in `/tmp` and are gone; the branches hold no
commits of their own. Their uncommitted edits survive only in the Codex logs of 2026-11-12.

1420 tests pass, but they pin the wiring between fakes, and the product behind them does not work:

- No step can start an app. `xdg-open firefox` fails and the command allow-list is
  `echo, ls, date, …`.
- Window and key steps call `xdotool`/`wmctrl`, which this machine lacks. The native X11
  path is off by default and types letters and digits only.
- Nothing ever writes an episode, so Memory is always empty and recall never finds anything.
- The microphone, when on, listens from launch with no wake word, no indicator and no way to
  mute it, and treats any speech in the room as a goal.
- `gui_click` has no resolver, vision has no caller, two settings are labelled
  "stored · not wired", "Rescan" is not wired.
- Nothing is confirmed. A plan may type `rm -rf ~` and press Return in an open terminal,
  which walks around the command allow-list.
- There is no release build: the sidecar is a Python script that needs the checkout.

## Product decision

Thera 1.0 is push-to-talk (or typed) goals carried out through a small set of actions that
work on any X11 desktop. Everything else is cut. ADR-0010 records what and why.

## Slices

One PR each. 32–35 land on `integration/v1`, because the new backend and the old window do not
speak the same protocol; `main` keeps working until 36 brings them over together.

| # | Slice | Done when |
|---|---|---|
| 31 | Environment: lockfiles, `scripts/setup`, `scripts/check`, CI on the same script, hooks, AGENTS.md | `scripts/check` ends in `RESULT: PASS` here and in CI |
| 32 | Backend: engine, planner, policy, X11, speech, history | A goal typed on a virtual desktop opens a real app; policy tests cover every action |
| 33 | Window and chip: one page, calm-ui, new mark | Screenshots of every state in light and dark |
| 34 | Release build: `.deb` and AppImage, end-to-end test on the built app | A clean container installs the `.deb` and runs a goal |
| 35 | Docs: README, architecture, glossary, ADRs, agent guide | Every sentence describes 1.0 |
| 36 | `integration/v1` to `main`, tag `v1.0.0` | Release attached, tracker closed |
