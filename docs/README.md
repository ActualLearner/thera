# Documentation

Each document describes Thera as it is today. Plans live in the tracker, history in git.

| Read | When |
|---|---|
| [`../README.md`](../README.md) | You want to install or use it |
| [`ARCHITECTURE.md`](ARCHITECTURE.md) | You are about to change code |
| [`../GLOSSARY.md`](../GLOSSARY.md) | You are naming something |
| [`agents/coding-standards.md`](agents/coding-standards.md) | You are writing or reviewing code or tests |
| [`design/README.md`](design/README.md) | You are touching anything visible |
| [`maintenance.md`](maintenance.md) | Something broke on its own, or you are updating or releasing |
| [`adr/`](adr/) | You wonder why, or want to reverse a decision |
| [`agents/issue-tracker.md`](agents/issue-tracker.md) | You are writing or picking up a ticket |

## Decisions in force

- [0010](adr/0010-scope-of-1.0.md): what 1.0 does, and what was cut
- [0011](adr/0011-spoken-phrases.md): fixed phrases decide what an interruption means
- [0012](adr/0012-one-policy.md): code decides what a plan may do, not the model
- [0013](adr/0013-window-build.md): the window is built with Vite, Preact and TypeScript
- [0014](adr/0014-packaging.md): how it is packaged

0001 to 0009 are from the hackathon. Each says at the top what replaced it.

## Background

These are kept as they were written and are not maintained: the
[concept](../thera_concept_rfc.md) Thera started from, and the provider surveys in
[`research/`](research/). The tickets and notes of the hackathon are in
[`.scratch/archive-hackathon/`](../.scratch/archive-hackathon/).
