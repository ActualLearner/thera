# Open Questions — Thera (Updated 2026-10-13)

Source of truth for unresolved architecture/design questions. Move items to ADRs/spec when decided; keep this file as the frontier before the next grilling round.

## Resolved (Moved)

- **Amend vs Steer** — Resolved Oct 13: unified into `Steer` (ADR-0003 Accepted, CONTEXT.md updated). Any mid-flight tweak or redirect is `Steer`.
- **Enqueue semantics** — Resolved Oct 13: FIFO, max 5, in-memory for hackathon, HUD-visible + voice- and click-cancellable, auto-drain, `enqueue`-while-idle → `Invoke`.
- **Abort side effects** — Resolved Oct 13: leave partial state as-is, no auto-undo; user may request undo via new Steer.
- **Status queries during execution** — Resolved Oct 13: answer live, read-only over `executor_state`, does not pause/interrupt Executor; HUD always live.

## Open

### P0 — Must Decide Before Ticket Slicing (`.scratch/thera/issues/02+`)

1. **Interrupt classifier threshold + training source**
   - What confidence threshold defines `ignore` vs `abort/steer/enqueue`? Initial RFC used 0.70 for abort/steer, 0.60 for ignore — are these calibrated or placeholder?
   - Do we train a local NeMo/SetFit head on canned utterances, or call a hosted Jev API? Local = privacy + latency win; hosted = faster to ship.
   - Depends on: chosen model size / where it runs (sidecar CPU vs Nebius).
   - Blocks: interrupt subsystem ticket, eval plan.

2. **Status-query voice surface**
   - `"what are you doing?"` as read-only answer while executing — is the voice answer a fixed template over `executor_state`, or a Tier-1 Nano call (risk: extra LLM latency while executing)?
   - If template, what fields are spoken (current step name, queue length, last error)?
   - Depends on: HUD state schema finalization.
   - Blocks: HUD + voice-response tickets.

3. **Memory `search` explicit vs implicit trigger**
   - Should `memory_search` fire automatically when Tier 1 detects a time signal (e.g., "Thursday") or only on explicit phrasing ("bring up the assignment from Thursday")? Current ADR-0002 says Tier 1 decides — but do we also offer an explicit command (`"search your memory for..."`)?
   - Depends on: Tier-1 prompt shaping.
   - Blocks: memory subsystem ticket, demo script.

### P1 — Should Decide This Week

4. **Wayland vs X11**
   - `xdotool`/`wmctrl` are X11-only. On Wayland (default on Ubuntu/Fedora), fallback is `ydotool`/`wtype` or XWayland. For the hackathon demo, do we pin to X11 session and document Wayland as a limitation, or add the `ydotool` fallback now?
   - Depends on: target demo machines (reviewer environment is not known).
   - Blocks: OSController ticket.

5. **Multimodal fallback (Tier 3)**
   - When Tier 2 text recovery fails, do we add a Tier-3 screenshot → Nemotron vision step for grounding? The RFC listed it as Tier 3 but spec marked it out-of-scope.
   - Depends on: Tier-2 error distribution during integration testing.
   - Blocks: not urgent; safe to leave out-of-scope unless Tier-2 proves insufficient.

6. **Per-message LoRA / weights as memory**
   - The per-turn LoRA training idea (conversation baked into weights via Token Factory): keep deferred to post-hackathon, or prototype a nightly LoRA refresh as a Compact Summary replacement?
   - Depends on: Token Factory fine-tune latency/budget and Nano memorization eval.
   - Blocks: nothing for hackathon; tracked for later.

### P2 — Tracked, Decide Later

7. **Deferred Queue persistence across reboot**
   - Hackathon keeps it in-memory and clears on reboot. Should a later version spill to `~/.thera/queue.json` so queued items survive restart?
   - Depends on: user expectation once Thera is daily-driver.

8. **Parallel / sub-agent execution**
   - Full parallel ActionSequences (sub-agents) while one waits — deferred for hackathon (focus contention). Explore after the single-threaded Executor + FIFO queue is proven.
   - Depends on: sub-agent design + focus arbitration.

## How to Update This File

- When a P0/P1 question is answered, remove it from Open and add a one-line entry under "Resolved" with the decision date and the pointer (ADR/spec line). Update the referenced ADR/spec in the same commit.
- Grilling rounds use this file as their frontier: every item here is a question we can ask without prerequisites; answered items push new questions outward.

## Resolved 2026-10-14 (AM)

- **GUI grounding → DOM vs vision**: Settled — four-step grounding resolver (CDP DOM → Chrome AX Tree → AT-SPI2 → EWMH) handles ~90-95% of cases without a screenshot. `screenshot` exists only as a Tier-2-only tool and is the last option. Deferred to the end of the build.

## Resolved 2026-10-14 (later)

- **Interrupt classifier source**: Hosted free-tier API. Jev-like classifiers shipped after Jev; do not train locally. Survey tracked below. Criteria: <100ms, ~0 cost, no training required, maps to `abort`/`steer`/`enqueue`/`ignore`.
- **Memory-search trigger**: **Implicit.** Tier 1 (Nano) chooses `memory_search` as a normal tool when it sees a reference the Live Window/Compact Summary cannot satisfy (e.g. a date like "Thursday"). No magic phrase. Prompt needs a handful of time-reference examples. `memory_search` stays in Tier 1's allowlist.
- **Endpointing**: **VAD floor + semantic classifier accelerator.** VAD (local, free, ~400ms silence) is the hard endpoint that always fires; the hosted semantic classifier on partial transcripts (~40ms/chunk, constant per chunk) fires *sooner* (350ms) when the thought is obviously complete, and suppresses firing while the user is mid-thought. Classifier-only was rejected: it has no way to distinguish a pause from a stop, so it fires early on half-sentences like "open chrome to...". Same hosted vendor as the interrupt classifier (reuse the client).
- **Tier 2 scope**: Milestone 1 is Tier 1 only, end-to-end, until a working demo passes. Tier 2 tickets come after.

## Newly on the critical path (milestone 1)

- **Hosted classifier provider selection** — now blocks both the interrupt classifier AND endpointing. Pick one this week. Candidates to survey: post-Jev intent classifiers with free tiers, HF-hosted small sequence classifiers, GLiNER-style zero-shot, small structured-output SLMs.
- **Planner-confidence dispatch threshold (opened 2026-10-15, Copilot review)** — `Pipeline` now refuses to dispatch any sequence with `confidence < min_confidence` (default `0.70`, provisional, reusing the RFC's abort/steer value; see `DEFAULT_MIN_CONFIDENCE` in `execution/pipeline.py`). The *value* is uncalibrated placeholder — real confidence distribution comes from ticket 03's hosted classifier. When Tier 2 escalation (ticket 06) lands, the hard stop below threshold should become a handoff.
