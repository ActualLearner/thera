# ADR-0002: Three-Layer Memory Model (PC Memory + Live Window + Long-Term Store)

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md): a fresh snapshot, and the history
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

## Addendum (2026-10-25): the shipped Long-Term Store is keyword-only, not vector

The Decision above specifies "SQLite + vector `episodes.db`" with an
`embedding` field per episode. What shipped in milestone 1 is SQLite FTS5 +
`LIKE` keyword retrieval and in-house term-frequency ranking — no embedding
column, no embedding model (B8: the tedium-dominate case was evaluated and
the dependency deliberately not added; see ticket 12's honest-gaps note).
`memory_search` degrades honestly (`SearchHits.method` says
`keyword`/`keyword+date-range`), so nothing overclaims semantic recall.
Vector recall is a named milestone-2 follow-up, not a silent regression.
