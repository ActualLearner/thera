# ADR-0012: Code decides what a plan may do, not the model

**Status:** Accepted
**Date:** 2026-12-25

## Context

The planner reads window titles, and a web page sets its own title. So a plan can carry a
stranger's wish. The hackathon version checked shell commands against a list, but let a plan type
anything into an open terminal and press Enter.

## Decision

- Every step passes `policy.admit`, which returns a move or refuses. Nothing else makes moves.
- `policy.question` decides whether the user has to agree, from the move, the user's own words and
  the window in front. The model has no say and is not told.
- What a question shows is written by our code from the move, in full. The model's reply is shown
  as the model's.
- Keys that open a launcher, an address bar, a console or a command palette count like a
  terminal: text after them needs a yes until the goal ends, also in the second plan.
- All questions of a plan come before its first move. During the run, a question comes back only
  if the window in front is not the one that was foreseen.
- Lists name what is allowed: commands and their options, keys, system shortcuts, well-known
  sites. What is not on a list is refused or asked about.
- The Allow button never has the focus, so a stray Enter agrees to nothing.

## Consequences

- Some harmless goals need a yes, such as a site that was not named. That is the intended side to
  be wrong on.
- A new action needs a rule, a label and tests in `test_policy.py` before it can do anything.
- An app with a command line of its own that is already open, or opens with a key we do not
  know, is not recognised. Enter still needs a yes there, unless the goal says to send.
- The policy limits what a plan can do. It does not protect against other programs on the same
  desktop, which on X11 can read and send keys themselves.
