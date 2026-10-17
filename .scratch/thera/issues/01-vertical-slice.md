# 01: Vertical slice — hold-to-talk → Parakeet → Nano → xdg-open → HUD event

**Status:** in review (`feat/ticket-01-vertical-slice`)
**Blocked by:** 00

**What to build:**

- [x] STT seam (`thera/audio/stt.py`) — injectable transport; `StubParakeetTransport` until the Parakeet endpoint is confirmed
- [x] `Tier1Planner` (`thera/planning/tier1.py`) — Nemotron-Nano via Nebius Token Factory, JSON gate on `TIER1_TOOLS` (`screenshot` rejected)
- [x] `Executor` + `LinuxController` (`thera/execution/`) — ordered steps, stop on first failure, explicit `unsupported_tool`
- [x] Latency instrumentation (`thera/latency.py`) + `scripts/latency_smoke.py`
- [x] Code review findings applied (allowlist single source, wire shape, docstrings)

**Known gap:** the <500ms budget is unproven — STT is stubbed. Needs `NEBIUS_API_KEY` + a real Parakeet transport (see `scripts/latency_smoke.py`).
