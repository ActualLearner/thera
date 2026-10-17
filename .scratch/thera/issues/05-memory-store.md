# 05: Memory store — Episodes + Live Window + flush

**Status:** ready
**Blocked by:** 00

**What to build:**

- [ ] `episodes.db` (SQLite) append-only store at `~/.thera/memory/`
- [ ] Live Window (last 6–10 turns) flushed to Episodes at 50% of the context window
- [ ] Async rolling Compact Summary (200–300 tokens) via Nano

Context cost is a bounded sawtooth (ADR-0002/0006), never unbounded.
