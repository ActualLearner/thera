# ADR-0001: Two-Tier Hybrid Runtime (Nano Fast Path → Super/Ultra Escalation)

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md): one model, and one second try
**Date:** 2026-10-13

## Context

Computer-use agents sit at two broken extremes: pure System-1 tools (Talon, Jev prototypes) are fast but fail without recovery; pure System-2 agents (Anthropic Computer Use, screenshot-based) are smart but too slow and token-heavy for ambient desktop use.

Thera must start acting within <500ms while still recovering from errors without user intervention. The Nebius x NVIDIA Personal AI Track rewards technical implementation on Nebius Token Factory + NVIDIA models (Nemotron) and coherent product design.

## Decision

Adopt a two-tier runtime:

- **Tier 1 — Fast Intent Path:** Nemotron-Nano on Nebius Token Factory, producing a structured `ActionSequence` via deterministic OS primitives. Target <500ms to first action. Handles ~90% of requests.
- **Tier 2 — Escalation Engine:** Nemotron-Super/Ultra on Nebius Token Factory. Triggered only on non-zero `ExitCode`, low confidence, or unresolvable plan. HUD shows "Trying again..." while it diagnoses and replans. Result is a new `ActionSequence`.
- **Executor** runs the ActionSequence step-by-step; on failure it yields to Tier 2 rather than continuing or silently crashing.

## Consequences

- Tier 1 must be constrained to tools the Nano can emit reliably; Tier 2 handles ambiguity and repair.
- Streaming STT (Parakeet) and Nano must be co-optimized for the <500ms budget; Tier 2 latency is allowed to be higher.
- Failure handling is architectural, not prompt-level: status indicator and retry are first-class UX.

## Alternatives Considered

- Single large model for everything — rejected: violates latency budget and token cost.
- Vision-only (screenshot → model) loop — rejected: too slow and heavy for Linux OS actions that have deterministic primitives (`xdg-open`, `xdotool`, `wmctrl`, `bash`).
