# 02: Tauri shell — tray + HUD

**Status:** wip — branch `feat/ticket-02-tauri-shell` (`cbedb48`, paused for rate limits; see `.scratch/thera/RESUME.md`)
**Blocked by:** 00

**What to build:**

- [ ] Tray icon + lifecycle (Tauri, Rust)
- [ ] HUD window: `Listening / Executing / Trying again / Stopped`, execution log, Deferred Queue panel
- [ ] IPC to the Python sidecar + sidecar supervision

Builds against a fake backend. Rust modules (hud/ipc/lib/main/tray/sidecar) + `src/hud` already committed; build unverified.
