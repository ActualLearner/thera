# ADR-0011: Fixed phrases decide what an interruption means

**Status:** Accepted
**Date:** 2026-12-25
**Replaces:** 0003, 0007

## Context

While Thera is busy, a sentence can mean stop, replace this, or do that afterwards. The plan was a
hosted classifier. The one that was chosen has a waiting list, and Groq as a stand-in would spend
the planner's daily limit. Listening now starts with a key press, so the question whether a
sentence was meant for Thera at all is gone.

## Decision

`hearing.py` looks for fixed phrases: "stop" and its relatives, "actually, …" and "… instead",
"then …" and "after that …", and yes or no while a question is open. A phrase counts only when it
is the whole sentence or stands at its edge. Everything else is a goal of its own and waits in the
queue.

## Consequences

- Immediate, free, works offline, and testable with plain examples.
- A change of mind in other words lands in the queue, where the user sees it and can press Stop or
  "Run now instead".
- It is English only, like the speech setting.
