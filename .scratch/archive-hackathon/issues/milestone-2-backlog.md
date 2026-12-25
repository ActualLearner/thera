# Milestone 2 — backlog (not sliced)

- Tier 2 repair (Nemotron-Super, repair-only: post-execution state, unpredicted errors, re-planning)
- ~~Tavily-backed web retrieval~~ — **rejected (2026-10-24):** grounding should come from what the agent can see (PC Profile, memory, live window), not the web; a `web_search` tool also costs a frozen-contract (A1) + Rust-mirror change and adds 1–2s to any turn that uses it
- Retry-table fallback (top-5 failure modes → deterministic fixes) if Tier 2 slips
- Speculative execution (start step 1 while step 2 generates)
- Parallel / sub-agent execution, Wayland support, per-message LoRA (post-hackathon)

Sources: `/to-tickets` quiz, `.scratch/thera/open-questions.md` P1/P2.
