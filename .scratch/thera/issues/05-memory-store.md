# 05: Memory store — Episodes + Live Window + flush

**Status:** done (merged PR #3, 2026-10-17)
**Blocked by:** 00

**What to build:**

- [x] `episodes.db` (SQLite) append-only store at `~/.thera/memory/`
- [x] Live Window (last 6–10 turns) flushed to Episodes at 50% of the context window
- [x] Async rolling Compact Summary (200–300 tokens) via Nano

Context cost is a bounded sawtooth (ADR-0002/0006), never unbounded.

**Review:** 2 rounds → clean. 189 tests passing at merge. Caveat (reviewer-acknowledged, tracked): `CapabilityStore._save` still shares a fixed `.tmp` name — same fixed-tmp tear class already surfaced in tickets 04/05 review; worth a pass if concurrent writers ever exist.
