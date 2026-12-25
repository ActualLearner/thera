# ADR-0010: What 1.0 does, and what was cut

**Status:** Accepted
**Date:** 2026-12-25
**Replaces:** 0001, 0002, 0004, 0005, 0006, 0009

## Context

The hackathon version had 1420 passing tests and did not work. No step could start an app, window
and key steps needed programs that were not installed, nothing was ever written to the memory,
and several settings were stored and never read. The tests pinned the wiring between fakes.

The project is meant to be finished: used, and left alone for a long time.

## Decision

Thera 1.0 turns one typed or spoken goal into a plan of at most twelve steps out of twelve
actions that work on any X11 desktop, checks them, asks about the risky ones and carries them out.

Cut, and why:

| Cut | Why |
|---|---|
| Two tiers of models, Nemotron on Nebius | No access without paying. One fast model plans, and gets one second try when a step fails |
| Clicking on things (browser DOM, accessibility tree, screenshots) | It never had a caller. Each way works in some apps only, and a wrong click cannot be asked about in words the user can judge |
| Always-open microphone, wake word, interrupting by voice at any time | It took every sentence in the room for a goal. The shortcut opens the microphone for one sentence |
| Hosted classifier for interruptions | [ADR-0011](0011-spoken-phrases.md) |
| Spoken answers, verbosity levels | Nothing spoke. The chip shows the answer |
| Machine profile, rolling summaries | The planner gets a fresh snapshot and the earlier turns that matter |
| Web search inside Thera | It opens the search in the browser |
| Tauri plugins for running programs | The shell starts one process itself |

## Consequences

- A goal that needs a click cannot be done. The planner says so instead of trying.
- The hackathon's target of 500 ms was never measured. Now every turn shows how long the first
  action took. Measured on one home connection in December 2026: a plan 0.3 to 0.9 s, and a
  three-second sentence 0.6 s with Groq or 1.4 s with Deepgram. So a typed goal starts within a
  second, and a spoken one takes one to two and a half after the last word.
- What was cut is in git history before `v1.0.0`.
