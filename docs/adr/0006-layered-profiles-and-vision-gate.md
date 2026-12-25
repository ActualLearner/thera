# ADR-0006: Layered Profiles, State, and the Vision Gate

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md): Thera does not click
**Date:** 2026-10-14

## Context

ADR-0005 fixed the grounding order (DOM → AX → AT-SPI2 → EWMH → vision) but left open how the resolver *knows* which rung to try, how long capability data survives, and how the whole-machine state ("what is open, minimized, focused") is maintained. Two failure modes were identified in review: (a) walking the full waterfall on every click costs 500–800ms worst case; (b) caching everything for a fixed TTL both over- and under-invalidates. A second concern is the user's ability to disable vision entirely, which requires Thera to *detect* when vision is genuinely needed rather than predict it in advance.

## Decision

### Four layers, each with its own lifetime

| Layer | Contents | Lifetime | Cleared by |
|---|---|---|---|
| **PC Profile** | installed apps, PATH binaries, common dirs, session type | persistent (`~/.thera/pc_profile.json`) | boot rescan, `Rescan PC` button in settings |
| **App Capabilities** | per-app: has CLI? DOM? a11y? canvas? how keyed | persistent (`~/.thera/capabilities.json`) | binary/version hash change, app close, action failure, 24h TTL |
| **Episodes** | every turn and action, forever | append-only (`episodes.db`) | never |
| **Live Window** | last ~6–10 turns | in memory | 50%-of-context flush into Episodes + Compact Summary |

### Capability-first resolution, waterfall as fallback

The App Capabilities entry names the rung the resolver starts at. The waterfall runs only when the profile is unknown or has just been invalidated:

```
capabilities["figma"] = {dom: false, a11y: false, canvas: true, cli: null}
  → skip rungs 1–4 entirely → report vision_required

capabilities["chromium"] = {dom: true, a11y: true}
  → try DOM; on miss try AX tree; done. Never touch AT-SPI2.
```

Capability entries record **how they were keyed** (`native` vs `webview`). Native apps key on binary hash and survive app restarts; Electron/webview apps key on the loaded page and are session-scoped, because the same binary renders different UIs.

### State is a tool, not a model

There is **no persisted `pc_state.json`**. Machine state is a query:

```
pc_state_snapshot() -> {apps, windows[{id,title,app,pid,state}], focused}   ~30ms
```

Called only when a step needs it. Window IDs are never cached across an app's lifetime; windows are resolved fresh each action and continuity comes from Episodes.

### Deictic resolution

Deictic references ("that", "it", "the one you just", "the last thing") resolve to **the most recent matching antecedent, whatever its kind** — latest episode, latest enqueued item, or latest window action. Thera acts on it rather than asking; a wrong guess costs one corrective turn, and the correction resolves to the next-most-recent antecedent from Episodes. If liveness fails (window gone, state changed), Thera explains in one sentence and offers the obvious next step.

### Cache invalidation is failure-driven, not time-driven

A click that misses is the signal that a layout changed. We do not detect theme or layout changes proactively; the failure invalidates the capability entry and the next action re-probes. TTLs exist only as a safety net against slow drift.

### The vision gate

- Global toggle in settings, **default off**, with the performance cost disclosed at the moment of enabling.
- Tier 1 has no `screenshot` tool. When the resolver returns `vision_required` and vision is off, Thera stops the sequence and tells the user the specific reason: *"The app 'figma' is a canvas app and doesn't support accessibility. Please turn on vision for actions on it."*
- Delivery follows the standard surface: voice when voice output is on, always as text in the chat. An additional popup may be shown; the popup is itself toggleable, because some users do not want notifications.
- When vision is on, the same condition routes to Tier 2 with a screenshot. `screenshot` remains Tier-2-only and always the last option.
- **No "point at it" fallback** — if the user is pointing, they may as well click.

### Build order

Tier 1 is built and tested alone first. The resolver's cheap rungs (DOM, EWMH) ship before a11y, and vision ships last. Tier 2 ships after Tier 1 has been measured end-to-end.

## Consequences

- Warm-path click cost drops to a single grounding call once an app's capabilities are known; the full waterfall is paid only on first contact with an app.
- A background **pre-warm service** watches for app launches and warms CDP/AX/AT-SPI2 connections off the action path, so warming can never add latency to a request. It warms on first *sighting* of an app, not on every spawned process.
- A persistent X11 client replaces per-call `wmctrl`/`xdotool` process spawns (~15–30ms each) with a long-lived connection (~1ms).
- AX trees are cached per tab and pruned to clickable/legible roles before caching; raw walks can exceed 10k nodes and would blow memory over a long session.
- The prompt is a **bounded sawtooth**, not constant: it grows O(n) within a window and resets at the 50% flush. Per-turn cost never exceeds half the context window.

## Alternatives Considered

- **Fixed TTL for all capability data** — over-invalidates stable native apps and under-invalidates webviews; replaced by per-keying invalidation with TTL as a safety net.
- **Persisted `pc_state.json`** — a cache of data that costs ~30ms to read live, with a staleness problem attached; cut.
- **Proactive theme/layout change detection** — not cheaply detectable; failure-driven invalidation is the honest signal.
- **Predictive ground-truth classifier for "cli / advanced / vision"** — the resolver already returns the answer empirically in ~20–50ms; a classifier would guess where a probe can simply ask. Capability lookup plus a cheap canvas query replaces it.
- **Point-at-it fallback** — rejected; redundant with clicking.

## Addendum (2026-10-19): EWMH is exempt from canvas-profile skipping

The ticket-06 grounding resolver deliberately deviates from the canvas example
above: `capabilities["canvas-app"] = {dom: false, a11y: false, canvas: true}`
skips the DOM and AX rungs but **does not** skip EWMH. Frame-button actions
(minimize/maximize/close) are window-manager operations that apply to canvas
apps just as much as to any other window, and vision remains Tier-2-only, so
dropping EWMH would strand those actions with no fast path. Recorded here so
the deviation is visible where the original example lives; pinned by
`test_canvas_profile_with_no_dom_or_a11y_falls_to_ewmh_only`.

