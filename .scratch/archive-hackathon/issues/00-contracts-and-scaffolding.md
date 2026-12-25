# 00: Contracts + scaffolding (prefactor)

**Status:** done (on main, `3e90f1f`)
**Blocked by:** —

**What to build:**

- [x] Repo scaffold: Tauri shell (`src-tauri/`, `src/hud/`) + Python sidecar (`backend/thera/`)
- [x] Frozen contracts in `backend/thera/contracts.py`: `ActionSequence`, `Step`, `StepResult`, `OSController`, `GroundingResolver`, `ClassifierClient`, `MemoryStore`, HUD IPC messages
- [x] Green pytest harness; single tool-allowlist source (`TIER1_TOOLS`)

Why first: every ticket builds against these types. Contract changes amend `docs/adr/0006` first.
