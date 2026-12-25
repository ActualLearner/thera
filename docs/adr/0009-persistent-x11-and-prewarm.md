# ADR-0009: Persistent X11 client + CDP/AX pre-warming

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md). The X11 connection stays open as decided here; the browser part is gone
**Date:** 2026-10-20

## Context

Two costs sit on the default action path even when every decision is already
made:

1. `LinuxController` spawns `wmctrl` or `xdotool` once per action. Each spawn
   pays process start, dynamic linking, and a fresh X11 connection before it
   sends the same handful of protocol requests. Ticket 16's **design target**
   for the pooled alternative is `~1 ms` versus `~30 ms` per spawn; neither
   number was measured on this repo's headless test box (A5).
2. The first CDP/AX grounding call in a session pays for Chrome page-target
   discovery, a websocket open, and the first accessibility-tree read.

ADR-0005 fixed the grounding order and ADR-0006 the capability gate; neither
says how the execution path reaches X11 or when Chrome should be warmed.

## Decision

- **One long-lived X11 connection, owned by `X11ConnectionPool`.** Actions are
  a typed command union (`KeyPress`, `TypeText`, `MovePointer`, `ClickButton`,
  `ClickAt`, window activate/close/minimize/maximize/move/resize), not raw
  argv. The pool's lifecycle is `Disconnected -> Connecting -> Ready -> Dead`
  with one pure `reduce(state, event, now)`; I/O is applied by the caller after
  the reduce (B6). `Dead` is terminal until an explicit `reset()`.
- **`python-xlib` is the adapter, not the seam.** `XlibConnection` turns a
  command into EWMH client messages (including `_NET_MOVERESIZE_WINDOW` for
  move/resize) or XTEST input. The
  seam stays the `X11Connection`/`X11CommandSink` Protocol, so tests inject a
  fake and the controller never imports `python-xlib`.
- **Fallback is the status quo, not an error.** `LinuxController` keeps building
  the exact argv it always built. If no sink is injected, the pool is `Dead`,
  the connection fails, or the adapter declines a command (e.g. layout-
  dependent punctuation in `type`), the controller spawns that argv. A warm or
  X11 failure never fails an action.
- **Warm on app sighting, off the action path.** `WarmService` receives the
  planned sequence's window-bearing steps (`gui_click.window_hint`,
  `wmctrl.window`, `xdotool windowactivate.window`) after the confidence gate.
  It only schedules the warm on an injected spawn seam (daemon thread by
  default); `CdpWarmup` opens a CDP session and issues
  `Accessibility.getFullAXTree`. Failures are labelled `WarmFailed`, never
  raised into the pipeline.
- **Defaults stay hermetic.** `LinuxController(x11=None)` and
  `Pipeline(warm=None)` preserve every existing caller and test with zero X or
  network access. The desktop composition root opts in with
  `build_default_x11_pool()` and a `WarmService(CdpWarmup())`.

## Consequences

- X11 only, consistent with the hackathon's documented X11 limitation. Wayland
  remains out of scope; the spawn fallback still behaves as before.
- `python-xlib` (and its `six` dependency) joins the backend runtime
  dependencies. Absence degrades to spawning rather than crashing.
- Native `type` supports letters, digits, space, tab, and newline; punctuation
  is declined because shifted keys are layout-dependent. xdotool (layout-aware)
  handles those through the fallback.
- Live EWMH/XTEST behaviour and the real warm latency are **unverified
  headlessly**. Tests pin command construction, lifecycle transitions,
  fallback, and pipeline scheduling against in-process fakes. The `~1 ms` /
  `~30 ms` and warm-cost figures remain design targets until a desktop-session
  benchmark exists.
- The pool serializes connection opening under its lock; the Executor's
  single-threaded model (ADR-0003) is assumed, not a concurrent-connect design.

## Alternatives Considered

- **Keep spawning per action.** No new dependency, but pays the cost this
  ticket exists to remove and leaves no seam for a persistent client.
- **Hand-roll the X11 wire protocol over a socket.** Rejected: protocol parsing
  is exactly the security-critical/tedious work B8 says not to hand-roll.
- **Eagerly open the display at controller construction.** Rejected: it makes
  every existing test and CI run attempt an X connection (A2) and turns a
  missing display into a startup failure instead of a labelled degradation.
- **Warm synchronously before the first step.** Rejected: it puts Chrome's
  setup cost back on the action path and lets a dead browser delay execution.
