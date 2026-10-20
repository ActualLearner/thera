# Agent workflow (milestone 1)

How each ticket is implemented, per the working contract established 2026-10-17 (session-3):

1. **Subagent-driven.** The quota budget changed: the driver session is thin (coordination, review reading, PR/gh calls). All per-ticket heavy work goes through a **subagent on the same model as the driver** (`opencode/deepseek-v4.1-flash-free` for both implementer and reviewer since 2026-10-19, per user directive; was `opencode/glm-5.3-flash-free`).
2. **`/implement`** drives every ticket: resume the branch, TDD at pre-agreed seams, run the full suite, close with `/code-review`, commit to the ticket's branch.
3. **`/code-review`** reviews the subagent's work before any PR (two axes in-context unless quota allows subagent axes).
4. One ticket at a time; commit before pausing; squash-merge PRs; never push to `main`. **Merge authority (standing order, 2026-10-17): the driver squash-merges a PR when (a) the reviewer subagent greenlights, or (b) it is evidently raising non-important issues / spiralling without reason — user pre-approval applies to every future PR and supersedes the per-PR "merge on the user's word" gate.**
5. Review loop, **Copilot substituted 2026-10-17 (later): out of quota for Copilot too** — a **fresh same-model subagent** now plays the adversarial reviewer that Copilot played: full-diff review of the branch, verified findings with file:line + severity, then fix → reply/record → re-review → repeat until it returns clean; merge on the user's word. (Observed convergence shape on a real diff: 6 → 3 → 1 → 1 → clean.)
6. No-fake-passes, hermetic tests, frozen contracts per `CONTEXT.md` + ADRs — unchanged. The full enforced standards set (incl. the 2026-10-20 additions: strong typing/mypy, schema-driven trust boundaries, algebraic exhaustiveness) lives in **`docs/agents/coding-standards.md`**; the reviewer checklist there (A1–A8 + B4) is part of every review round.
7. Earlier contract (sessions 1–2) was "no subagents, work in-context"; superseded by rule 1 when the user's plan allows them again.
