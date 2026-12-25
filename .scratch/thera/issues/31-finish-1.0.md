# 31: Finish Thera 1.0

Status: done
Started and finished: 2026-12-25.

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

## What came of it

| # | PR | Checked how |
|---|---|---|
| | #20: the open work on `integration/hud-v3` to `main` | Its own tests |
| 31 | #21 | `scripts/check` here and in CI |
| 32 | #22 | 222 backend tests, 8 with real windows and keys |
| 33 | #23, with the shell | The built app from a typed goal to a changed desktop; screenshots |
| 34 | #24 | The `.deb` in clean Ubuntu 24.04 and Debian 13 containers, the AppImage, real speech |
| 35 | #25 | Links and quoted messages checked against the code |
| | #26: five gaps from a last review: whose server gets a key, launchers and address bars, Space after Tab, addresses from titles, focus | New tests, and 200 tries on KWin |
| 36 | #27, tag `v1.0.0` | The files of the draft release: checksums, the end-to-end test on both, clean Debian 13 and Ubuntu 24.04 containers |

The shell moved from 34 to 33, because the new window could not start without it.

Real calls made along the way, all with made-up desktops: Groq 10 plans, 3 transcripts, 1 list of
models; Deepgram 4 transcripts, 1 list of projects.
