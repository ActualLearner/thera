# ADR-0004: Thera Solution Architecture (Submission Scope)

**Status:** Superseded by [ADR-0010](0010-scope-of-1.0.md) and [`ARCHITECTURE.md`](../ARCHITECTURE.md)
**Date:** 2026-10-13

## Context

Spec `.scratch/thera/spec.md` and CONTEXT.md define the vocabulary, but the solution architecture — modules, seams, storage, and execution flow — needs to be pinned for ticket slicing and for the Personal AI Track submission narrative.

## Decision

- Refer to Spec `.scratch/thera/spec.md` for module breakdown, interfaces, memory model, and interrupt semantics.
- The architecture for the hackathon submission is exactly that spec: Desktop Shell (Tauri), Agent Backend (Python sidecar), OSController/LinuxController, Executor, three-layer memory (`~/.thera/memory/`), and the barge-in Interrupt Classifier with FIFO deferred queue.
- Single high seam for tests: OSController + memory store + stubbed Token Factory; no lower seams introduced yet (see `.scratch/thera/issues/01-spec-seams-and-tickets.md`).

## Consequences

- Tickets should follow the spec's module boundaries; any deviation must update the spec first.
- Wayland fallback, vision Tier 3, and per-message LoRA remain out of scope and must not allocate tickets.

## Alternatives Considered

- Splitting to multi-context CONTEXT map — rejected (single context is sufficient for a tray companion; no second bounded context).
