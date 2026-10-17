# Agent workflow (milestone 1)

How each ticket is implemented, per the working contract established 2026-10-17 (session-3):

1. **Subagent-driven.** The quota budget changed: the driver session is thin (coordination, review reading, PR/gh calls). All per-ticket heavy work goes through a **subagent on the same model as the driver** (`opencode/glm-5.3-flash-free` as of this date).
2. **`/implement`** drives every ticket: resume the branch, TDD at pre-agreed seams, run the full suite, close with `/code-review`, commit to the ticket's branch.
3. **`/code-review`** reviews the subagent's work before any PR (two axes in-context unless quota allows subagent axes).
4. One ticket at a time; commit before pausing; squash-merge PRs; never push to `main`.
5. Review loop with Copilot on GitHub: fix → reply to thread → resolve → wait for next pass → merge when converged (verdict escalates 6 → 3 → 1 → 1 → clean on a real diff; merge on the user's word).
6. No-fake-passes, hermetic tests, frozen contracts per `CONTEXT.md` + ADRs — unchanged.
7. Earlier contract (sessions 1–2) was "no subagents, work in-context"; superseded by rule 1 when the user's plan allows them again.
