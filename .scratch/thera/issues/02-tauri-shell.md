# 02: Tauri shell — tray + HUD

**Status:** done — branch `feat/ticket-02-tauri-shell` (`main` merged; builds + tests verified on headless Linux)
**Blocked by:** 00
**Builds against:** the fake backend (`backend/scripts/fake_backend.py`, wired as the sidecar placeholder)

**What to build:**

- [x] Tray icon + lifecycle (Tauri, Rust)
- [x] HUD window: `Listening / Executing / Trying again / Stopped`, execution log, Deferred Queue panel
- [x] IPC to the Python sidecar + sidecar supervision

Rust: `cargo check` / `cargo build` / `cargo test --lib` green (15 tests). TS/JS: `node --test` green (29 tests). The Deferred Queue panel is HUD-display + cancel-command plumbing (`cancel_goal` → sidecar stdin); the queue itself remains the Agent Backend's (ticket 11). Real backend wiring is still the fake — no STT/classifier is connected yet.
