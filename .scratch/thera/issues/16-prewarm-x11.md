# 16: Pre-warm service + persistent X11 client

**Status:** done (implemented on `feat/ticket-16-prewarm`; live X11/CDP verification pending a desktop session)
**Blocked by:** 06, 07

**What to build:**

- [x] CDP/AX warmed on app sighting, off the action path
- [x] Long-lived X connection replacing per-action `wmctrl`/`xdotool` spawns (~1ms vs ~30ms)

## Notes / status

**Implementation**

- `backend/thera/grounding/warm.py` — `WarmService` schedules CDP/AX warming
  when an app is sighted. Sightings come from a planned sequence's
  window-bearing steps (`gui_click.window_hint`, `wmctrl.window`,
  `xdotool windowactivate.window`); X window ids are skipped because they name
  a window, not an app. `Pipeline` calls `observe_sequence()` **after the
  confidence gate and before dispatch**; the call only schedules work on the
  injected spawn seam (daemon thread by default), so the action path never
  blocks on Chrome. `CdpWarmup` opens one CDP session and issues
  `Accessibility.getFullAXTree`. Duplicate/app-in-flight sightings are skipped;
  a failed warm is recorded as `WarmFailed` (A3) and may be retried on a later
  sighting. Outcomes are a B3 union (`WarmReady` | `WarmFailed` — the
  not-scheduled duplicates simply leave the last outcome untouched).
- `backend/thera/execution/x11.py` — typed command union (`KeyPress`,
  `TypeText`, `MovePointer`, `ClickButton`, `ClickAt`, window
  activate/close/minimize/maximize/move/resize), `X11ConnectionPool`, and the
  pure lifecycle `reduce(state, event, now)` for
  `Disconnected -> Connecting -> Ready -> Dead`. `Dead` is terminal until an
  explicit `reset()`; no per-step reconnect storm. Attempts are a B3 union
  (`X11Performed` | `X11Unavailable`). Side effects (open/close) are applied by
  the pool after the reduce (B6).
- `backend/thera/execution/x11_xlib.py` — real `python-xlib` adapter: EWMH
  client messages for window management (including `_NET_MOVERESIZE_WINDOW`
  for move/resize), XTEST for pointer/keyboard. Window refs accept `0x…`/decimal ids or titles
  (case-insensitive, last match). Commands it cannot do natively (e.g.
  layout-dependent punctuation in `type`, missing XTEST) raise
  `X11UnsupportedError`, which keeps the pool `Ready` and falls back only for
  that command.
- `backend/thera/execution/linux.py` — additive `x11: X11CommandSink | None`
  injection. `xdotool`/`wmctrl`/`gui_click` now build the same argv **and** a
  typed command; the native path is tried first, and anything other than
  `X11Performed` (no sink, pool dead, unsupported command, broken sink) spawns
  that exact argv as before. Bad arguments are still rejected before either
  path. Default `None` keeps every existing caller hermetic.
- `backend/pyproject.toml` — declares `python-xlib>=0.33`; `six` comes with it.
  Lazy import, so a missing package degrades to spawning.
- `docs/adr/0009-persistent-x11-and-prewarm.md` — decision record for the
  persistent client + warm service (dependency, fallback, FSM, limits).

**Latency honesty (A5)**

- `~1 ms` pooled dispatch vs `~30 ms` per spawn, and the warm's avoided setup
  cost, are **design targets, not measurements**. No X/CDP latency was measured
  on this headless box. Every code/docstring mention is labelled as such.

**Verification at this tip**

- `pytest`: **843 passed** (merged integration tip 767; +76 new).
- `node --test`: **42 passed** (merged integration tip).
- `git diff integration/milestone-1 -- backend/thera/contracts.py`: **0 lines**.
- New tests are hermetic (A2): fake warmer/spawner/session for warm, fake
  opener/connection for the pool, fake `python-xlib` namespace + in-process
  display for the adapter, and the controller tests assert zero spawns on the
  native path and exact-argv fallback otherwise.

## Honest pending

- **Live EWMH/XTEST behaviour is unverified.** The test box has no X display
  (and no `python-xlib` installed in the venv), so `XlibConnection`'s real
  root-addressed `send_event`/`xtest_fake_input` calls are code-path-only. Its
  command construction is pinned against a fake namespace (including the
  root-window address, since addressing the client window is silently ignored
  by most WMs); an out-of-tree sanity check against the real `python-xlib`
  classes validated the `ClientMessage` shape/API, but not a live server.
- **No desktop composition root is wired yet.** `Pipeline(warm=None)` and
  `LinuxController(x11=None)` are the defaults; the shell/sidecar wiring must
  opt in with `WarmService(CdpWarmup())` and `build_default_x11_pool()`.
- **Warm-before-launch ordering.** Warming is triggered by the plan's sighting,
  before dispatch. For an app that is already open (the common grounded-action
  case) this moves the first CDP/AX setup off the action path. For an app that
  the same sequence launches (`xdg-open` then `gui_click`), the warm may run too
  early, fail harmlessly, and not benefit the later step. No claim is made
  otherwise; a post-launch sighting event is future work.
- **Native `type` is conservative.** It types letters/digits/space/tab/newline
  (uppercase via Shift) and declines punctuation because shifted keys are
  layout-dependent; xdotool handles those via fallback.
- Real warm p50/p99 and spawn-vs-pooled latency remain unmeasured until a
  desktop benchmark exists.

## Conflicts / in-flight notes

- Tickets 15 and 11 landed on `integration/milestone-1` before this branch's
  final merge. Both conflicts were in `pipeline.py` and purely additive:
  the constructor gained optional `chat`/`warm`/`deferred_queue` parameters,
  and the module docstring gained one paragraph per ticket. Resolved by keeping
  every addition; the pre-dispatch warm hunk stayed after the confidence gate
  and before `_execute_sequence`. No contract change.
- This branch also touches `linux.py` additively (new optional `x11` parameter
  + command construction around the existing argv). Ticket 11's queue work does
  not touch the new `grounding/warm.py` or `execution/x11*.py` files, and only
  borders `pipeline.py` at the execution bracket.
- Ticket 15's HUD/chat work does not touch the new X11/warm modules either.
