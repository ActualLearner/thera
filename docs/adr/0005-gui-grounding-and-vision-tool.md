# ADR-0005: GUI Grounding Resolver and Tier-2 Vision Tool

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md): Thera does not click
**Date:** 2026-10-14

## Context

Thera must act on the Linux desktop beyond CLI: minimize windows, click buttons the user sees, and handle browser content. Two extremes both fail: pure CLI (`xdg-open`/`bash`/`wmctrl`) cannot click arbitrary controls; pure vision (screenshot → VLM → coordinates per click) is universal but costs ~1–2s per click and breaks the <500ms Tier-1 budget.

On Linux the grounding landscape is mixed: browser DOM is rich (especially via CDP), desktop a11y via AT-SPI2 covers ~80% of native apps, and window management via EWMH is deterministic — but Canvas/WebGL, games, and some custom toolkits have neither DOM nor a11y. Prior decision (ADR-0001) kept the Executor on deterministic tools; the open question was how to give Tier 2 a universal last resort without paying vision cost on every action.

## Decision

Adopt a **grounding resolver with strict ordering** and a **Tier-2-only `screenshot` tool as absolute last option**:

1. **DOM via CDP** — `querySelector` / `getByText` / pierced shadow DOM → `getBoundingClientRect()` → `xdotool` click. ~50ms. Covers ~85–90% of browser tasks. Live DOM after JS is queried, so JS-generated buttons are included.
2. **Chrome AX Tree** (`Accessibility.getFullAXTree` via CDP) — ~100ms. +~5% for closed shadow DOM or non-`<button>` divs that lack a direct DOM query.
3. **AT-SPI2** (`pyatspi`/`dogtail`) — ~100ms. For desktop apps (GTK, Qt, Electron, Java). Mirrors the `computah` approach, adapted to Linux.
4. **EWMH / computed frame** — ~50ms. Minimize/maximize/close/move via `wmctrl` and frame extents; always available on X11.
5. **Vision last** — `screenshot` tool → JPEG → Tier 2 (Nemotron-Super/Ultra multimodal via Nebius Token Factory) → `(x, y)` → `xdotool`. Only when the resolver returns `no_grounding` for all of 1–4, and only inside Tier 2. HUD shows a "👁 Vision" indicator while a frame is held.

Rules:
- `screenshot` is **not in Tier 1's allowlist**. Tier 1 must fail with `reason: "no_grounding"` before Tier 2 may use it.
- Implementation is **deferred to late build**: the resolver ships in order 1–4 first; vision is added only after core (Tier 1 → Executor → Tier 2 text recovery, memory, barge-in, deferred queue) is stable. This protects the hackathon schedule — vision is not on the critical path for a passing demo.

## Consequences

- Common tasks (open browser tab, minimize window, click a web button) stay <500ms and are deterministic.
- Canvas/WebGL/games and "what is on screen?" queries are still reachable, but only through Tier 2 and only when needed — the judge demo can show one canvas click to prove universality without paying vision latency everywhere.
- Evaluation adds a `no_grounding → vision` path and must cover the false-positive cost of unnecessary screenshots.
- Wayland limitation remains (ADR open question): `xdotool`/`wmctrl` are X11-only; handled separately from grounding.

## Alternatives Considered

- **Vision-first / vision-only (Anthropic Computer Use style)** — universal but violates latency budget; rejected.
- **a11y-only (computah style, no vision)** — fast but fails silently on canvas and a11y-less apps; rejected because the failure would have no recovery.
- **Hardcoded vision fallback in Executor** — replaced by a model-chosen `screenshot` tool so Tier 2 can decide whether vision is needed at all for a given recovery.
