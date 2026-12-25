# 23: Groq fallback classifier behind the frozen contract + ADR-0007 amendment

**Status:** merged — milestone-2 PR #18 squash-merged to `main` as `07dffb6` (2026-10-27); reviews: per-ticket GO (+3 folds) + final whole-tree GO. Live p50/p99 pending the user's `GROQ_API_KEY` (`classifier_probe.py --provider groq`).
**Blocked by:** none (hermetically testable; live leg gated on user's `GROQ_API_KEY`)
**Source:** user directive 2026-10-26 ("search for a Jev-like classifier, free with API key") + `docs/research/free-provider-options-2026-10-26.md` Q1 (winner: Groq free tier `openai/gpt-oss-20b`, strict structured outputs, the 2-jobs pattern fits ONE POST — contradicting ADR-0007's stale "two prompts in practice" note; runner-up Gemini).

## What to build

1. **`GroqClassifierClient` implementing the same frozen classifier seam the `JevClassifierClient` implements** — STUDY first: `backend/thera/classifier/` (the frozen `ClassifierClient` protocol/contract + existing answer-map msgspec conversion from ticket 17) and make the Groq client emit the identical typed output the pipeline consumes (interrupt label ∈ abort|steer|enqueue|ignore + turn-completeness), never invented values. One POST per evaluation using a single strict schema `{action: enum[…], complete: bool}` per the research doc's curl shape (base `https://api.groq.com/openai/v1`, env names `GROQ_API_KEY`, `GROQ_CLASSIFIER_MODEL` default `openai/gpt-oss-20b` — verify against the research doc's exact pinning and mirror its honesty notes on uncalibrated confidence).
2. **Selection order in `composition.py`/boot (keyless-first honesty preserved)**: `TYPESAFE_API_KEY` → Jev (unchanged, calibration win kept); else `GROQ_API_KEY` → Groq client with a boot note naming the fallback openly (upgrade the existing `classifier: DEGRADED` line to name which leg is active: `classifier: Groq fallback — no TYPESAFE_API_KEY; …`); else today's floor-agreeing degraded behavior UNCHANGED (this is the no-key demo safety net — never regress it).
3. **Hermetic tests**: fake HTTP transport fakes (reuse `tests/composition_fakes.FakeHttpClient`), strict-schema parse + malformed-response honesty (labelled degrade, no crash, no invented label), selection order, and the 1-POST claim pinned by counting fake calls.
4. **Docs**: amend `docs/adr/0007-classifier-provider.md` per its own addendum conventions: record (a) the research doc x-ref + date, (b) Groq fallback primary-when-no-Jev-key decision + model/base/env names, (c) correction of the stale "two prompts needed in practice" line (one strict-schema POST does cover both jobs), (d) confidence caveat. Append the research file `docs/research/free-provider-options-2026-10-26.md` to the repo (it was produced alongside this ticket; include it in the branch, referenced from the ADR). Runbook §2 gains the `GROQ_API_KEY` row (feeds: real interrupt classifier labels; absent → floor-degraded, one labelled line).
5. **Probe support**: `backend/scripts/classifier_probe.py` (exists, probes p50/p99) — extend minimally to accept `--provider {typesafe,groq}` (default: auto by env presence), so the user can measure the Groq leg as soon as their key exists.

## Acceptance criteria

- Full gates green: full pytest, mypy clean, node 55 untouched, `git diff main -- backend/thera/contracts.py` = 0 lines.
- Scope: `backend/thera/classifier/`, `composition.py` boot note + selection, tests, scripts probe, ADR doc, research doc, runbook row. No audio/HUD/Rust files.
- Degraded no-key pipeline behavior byte-identical to today (tests pin it).
- Out of scope: HUD, STT (ticket 22), Gemini runner-up implementation.
