# Coding standards

Formatters, linters and type checkers enforce what they can (`scripts/check lint types`). These are
the rules that need judgement. A review checks them.

## Failures

- **Bad data gets an answer, bad logic crashes.** What comes from outside (a model, a file, a
  provider, another program) may be wrong at any time: catch it where it enters, and say so in a
  sentence the user can act on (`TheraError`). A state our own code should never reach raises. A
  `try` that hides a bug is one.
- **Never claim what did not happen.** A step is done when its effect was seen: the window is
  there, the window has moved. A number in a doc, a comment or a PR was measured, or says that it
  is a target.

## Boundaries

- **Decode at the edge.** Everything from outside becomes a typed value through `msgspec`, serde or
  the generated types before anything else touches it. No `dict` crosses a module boundary.
- **Messages have one source**, `protocol.py`. Run `scripts/protocol` after changing it.
- **Decisions are tagged unions**, matched to the end with `assert_never`, so that a new kind fails
  the type check instead of a run.
- **Everything outside is passed in**: paths, clocks, the environment, HTTP clients, the desktop.
  An interface needs two real implementations; a test's fake counts as one.

## Security

- A change to `policy.py` comes with a test for what it lets through and one for what it stops.
- Text from outside is data in the prompt and text on the screen. It never becomes markup, a
  shell command or a path without the policy.
- Keys go only to the service they belong to, and never into a log, a message or an error.
- What the planner is sent has a test that names it. The README's section on privacy lists it.

## Tests

- **Test what a user or a caller would notice**, through the public surface: a goal goes in, moves
  and a turn come out. The old suite had 1420 tests of how fakes were wired, and the app could not
  open an app.
- **Fakes stand for the world, not for our own modules.** `world.py` fakes the desktop and the
  model; the engine, policy and history in those tests are real.
- **Real processes and real windows** belong to `test_service.py`, `scripts/check desktop` and
  `scripts/check app`. No test reaches the internet or sleeps to hide a race.
- A bug fix starts with the test that shows the bug.
- Expected values are written out, not computed the way the code does it.

## Reading

- Code says what it does through names and small modules. Comments say why: a trap, a limit, a
  decision with its ADR.
- A docstring promises what the code does today.
- A dependency is worth it for what is tedious and easy to get wrong: HTTP, SQLite, X11,
  bundling. Small grammars and decisions are written here.
- Every `noqa`, `type: ignore`, `biome-ignore` and `allow` states its reason.
