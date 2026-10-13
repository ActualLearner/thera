# ADR-0002: Three-Layer Memory Model (PC Memory + Live Window + Long-Term Store)

**Status:** Accepted
**Date:** 2026-10-13

## Context

Personal AI Track requires persistent, private memory. Sending full history each turn grows context to O(n²) and breaks the <500ms Tier-1 budget. Forgetting everything on boot breaks companion expectations and track scoring.

Thera needs to remember across reboots without resending history, support time-based recall ("assignment from Thursday"), and keep per-turn token cost constant.

## Decision

Use three layers plus structured PC Memory:

- **PC Memory** (`pc_profile` + `system_state` + `user_profile`): structured JSON, rebuilt at boot (~200ms) and diffed. Always sent to Tier 1/2.
- **Live Window**: last 6–10 turns, in memory, sent every turn. No boot reset; cleared only on flush.
- **Compact Summary**: 200–300 token rolling summary of flushed windows + Long-Term Store gist. Sent every turn. Updated async after each flush by Nemotron-Nano.
- **Long-Term Store**: SQLite + vector `episodes.db` at `~/.thera/memory/`. Append-only `{timestamp, transcript, actions, result, embedding}`. Accessed only via `memory_search` tool when Tier 1 decides it is needed (e.g., time-based or long-ago queries). Never sent raw.

**Flush rule:** When Live Window exceeds ~50% of the model's context window, summarize it via Nano, append to Long-Term Store, clear the window, and roll the summary forward. This is data-driven, not time-driven. Boot does not flush.

## Consequences

- Per-turn prompt is O(1) constant: PC Memory + Compact Summary + Live Window + (optionally 1–2 retrieved episodes). No O(n²) growth.
- Time-based recall is a Tier-1 tool choice (`memory_search`), not a separate classifier.
- Async summarization keeps the fast path non-blocking; summary staleness is bounded to one window.

## Alternatives Considered

- Daily reset to a new conversation + daily summary — rejected: loses intra-day continuity and still truncates long sessions arbitrarily.
- Per-message LoRA fine-tuning (weights as memory) — deferred: intriguing but behind the 50% flush in build risk; reconsider post-hackathon as a Compact Summary replacement via Token Factory adapters.
