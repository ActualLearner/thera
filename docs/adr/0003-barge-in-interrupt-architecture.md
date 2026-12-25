# ADR-0003: Barge-In Interrupt Architecture (Jev-Style Classifier → Abort / Steer / Enqueue)

**Status:** Superseded by [ADR-0011](0011-spoken-phrases.md)
**Date:** 2026-10-13

## Context

Users must be able to speak to Thera while it is executing: to abort, to redirect mid-flight (whether by replacing the goal or patching how it is done), or to queue work for after. As discussed in `.scratch/thera/spec.md` and the subsequent architecture review, the initial four mid-flight labels (`abort / steer / amend / enqueue / ignore`) were reduced to three after consolidating `amend` into `steer`. Forwarded requests while executing should follow a coding-agent-like mental model: a written message enqueued in order, with the option to interrupt now (steer gently), wait until done (enqueue), or cancel.

Additional use-cases raised:
- queued goals should be visible in the Companion UI HUD and cancellable by voice and by HUD,
- the queue is FIFO and drained automatically after the current ActionSequence completes,
- the HUD must show both the execution log and the Deferred Queue,
- status queries (`"what are you doing?"`) should answer live without pausing execution (challenging but desired; defer to Tier 1 read of `executor_state` if achievable),
- abort leaves partial state as-is (no automatic undo).

Parallel execution / sub-agents (running a second ActionSequence while the first waits on e.g. Claude Code) was raised as a desired extension but is deferred.

## Decision

- Continuous barge-in audio during execution is routed to an **Interrupt Classifier** (Jev-style discrete, non-autoregressive, single forward pass ~30ms), not to Tier 1. This classifier owns the audio tap while the Executor or Tier 2 is active.
- The classifier outputs exactly `abort` / `steer` / `enqueue` / `ignore` (`ignore` suppresses background chatter). `amend` is removed; any mid-flight tweak (`"use Firefox instead"`) is classified as `steer` and resolved by Tier 1/2 replanning with the updated transcript — whether the steer patches the current goal or replaces it is decided by the prompt context, not by the classifier label set.
- Effects:
  - `abort` kills the current Executor step and stops the ActionSequence; HUD shows `Stopped`. No undo of prior steps unless the user explicitly requests it.
  - `steer` aborts the current step and creates a new ActionSequence from the new transcript; the new transcript is treated as the source of truth for what to do next.
  - `enqueue` pushes a goal string onto the FIFO **Deferred Queue** (in-memory for the hackathon, max 5, visible in HUD with cancel). The queue drains automatically after each ActionSequence completes; if Thera was idle and an `enqueue` phrasing is used, it degrades to an immediate `Invoke`.
  - `ignore` does nothing.
- Tier 1's `memory_search` and tool choices remain separate and run only at planning time on non-barge-in transcripts.
- **Executor is single-threaded** for the hackathon. Parallel ActionSequences / sub-agents are tracked as a post-hackathon exploration (see OUT-OF-SCOPE below); focus contention via `xdotool`/`wmctrl` makes true parallelism unsafe on a single desktop.

## Consequences

- One unified `steer` label reduces classifier training data fragmentation and removes an LLM-level decision that previously duplicated Tier 1/2 work.
- The Deferred Queue needs explicit FIFO + max-size + cancel semantics; callers must not assume durability across reboot (in-memory for hackathon).
- Evaluation must cover false-abort and missed-steer rates. HUD + voice cancel of queued items is a user-story-level promise (update `.scratch/thera/spec.md` stories accordingly).

## Out of Scope

- Multi-agent parallel execution of queued goals while waiting (e.g., running a second stream while the first blocks on `claude`). Tracked as post-hackathon exploration; if later pursued, requires a sub-agent or multi-Executor design with window-focus arbitration.

## Alternatives Considered

- Keeping `amend` as a separate label — reviewed Oct 13 and rejected: both `amend` and `steer` interrupt the current step and require replanning; splitting them pushed a goal-equivalence decision into the low-latency classifier where there is no transcript-level context, while merging them lets Tier 1/2 decide with full prompt.
- Routing barge-in through Tier 1 Nano — rejected for latency (STT + LLM >>30ms budget).
- Keyword-only abort — rejected as too brittle for `steer`/`enqueue` phrasing.
