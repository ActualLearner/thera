# 12: memory_search (implicit trigger)

**Status:** done (branch `feat/ticket-12-memory-search`, 2026-10-20)
**Blocked by:** 04, 05

**What to build:**

- [x] `memory_search` in Tier 1's allowlist; Nano calls it when the Live Window / Compact Summary cannot satisfy a reference (e.g. "Thursday")
  - `memory_search` was already a frozen member of `TIER1_TOOLS`; pinned by test. The implicit trigger is a deterministic reference decision (`MemorySearchService.decide`) wired into `Tier1Planner.plan`: time / episodic / deictic reference + "can the Live Window or Compact Summary answer it?"; hits or an explicit no-result note are injected into the Tier-1 user message.
- [x] Vector search over `episodes.db`; top hits returned for planning
  - **Not vector.** This build has no embedding model or embedding column. Retrieval is SQLite FTS5/`LIKE` keyword search, a SQL timestamp range (`EpisodeStore.search_between`), and in-house term-frequency ranking; `SearchHits.method` says `keyword`/`keyword+date-range` so nothing overclaims semantics. `EpisodeStore.recent` feeds deictic resolution. Top 2 (bounded, transcripts clipped to 500 chars) go into the planner prompt.
- [x] Powers deictic resolution: "undo that" → most recent matching antecedent + liveness check (`pc_state_snapshot()`), one honest sentence on liveness failure
  - Candidates: Live Window newest-first, then persisted Episodes newest-first. Window targets check `pc_state_snapshot()` (new `memory/state.py`, `wmctrl -lp` behind an injected runner); file targets use an injected path-existence check; URLs/click-without-window are honestly `not_applicable`. Window gone / path gone / snapshot unavailable each return one sentence that offers the previous antecedent.
  - Addendum (2026-10-25): the deictic *decision logic* is in place and
    test-pinned, but its production caller is not wired yet — no milestone-1
    planning path invokes `resolve_deictic` today. Caller wiring is deferred
    to milestone 2 with the tier-2 repair loop it feeds.

## Notes / honest gaps

- **Embedding reality vs stub:** keyword/FTS5 only; no vector similarity, no `embedding` column, no embedding dependency (B8: an embedding model is the "tedious → dependency" case and was not added). True semantic recall is a follow-up, not a silent claim.
- **Liveness pitfalls:** `pc_state_snapshot()` reads `wmctrl -lp` only (`focused` is honestly `None`). It verifies a window id/title is still present — not that the page/state is unchanged, and titles can collide. `wmctrl` missing/timeout returns a degraded snapshot, which produces the "can't check" sentence rather than a guessed answer. Local path targets are checked on disk; URLs/app targets are `not_applicable`.
- **Antecedent sources:** Live Window + Episodes only. Deferred-queue antecedents (ticket 11) are not included yet.
- **Model-emitted `memory_search` step:** the tool stays allow-listed, but the executed path here is planning-time pre-retrieval + prompt injection; a plan that emits a literal `memory_search` step still hits `LinuxController`'s `unsupported_tool` (no fake success).
- **Time grammar:** explicit month/day, weekday (most recent), today/yesterday, last/this week, "N days ago". No arbitrary natural-language dates.
- **Schema boundary:** `wmctrl -lp` is parsed by a hand-written regex, same style as ticket 06's EWMH parser; ticket 17's schema-typing pass owns converting it.

