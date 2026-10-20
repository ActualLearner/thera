# 08: Settings + persistence

**Status:** PR ready — branch `feat/ticket-08-settings`
**Blocked by:** 00

**What to build:**

- [x] `~/.thera/settings.json`: vision toggle (global, default off), Rescan PC, input modes (hold-to-talk default), Vision-Needed popup toggle, voice verbosity
- [x] Rescan rebuilds the PC Profile (ticket 04)

**Built:**

- `backend/thera/settings.py` — `SettingsStore` with injectable settings path, profile path, clock, and profile builder. Four typed fields: `vision_toggle` (default `false`), `input_modes` (`hold-to-talk` default, `wake-word` alternative), `vision_needed_popup_toggle` (default `true` / opt out), `voice_verbosity` (`silent` / `smart-on-error` / `full-voice`, spec user story 9 vocabulary).
- Persistence: atomic unique-temp write; missing file → defaults with `MISSING`; corrupt/unreadable file → defaults with `CORRUPT`/`UNREADABLE`, an actionable `reason`, a log warning, and a `corrupt` signal (`true` for both statuses) — corrupt data is never read as valid and a normal save refuses to overwrite it while it is still present (delete/move it and retry, or pass `force=True`); unknown keys are kept, warned about, and re-emitted; save failures return `SaveResult(saved=False, reason=...)` instead of raising.
- `rescan_pc()` — fresh, write-only PC-Profile rebuild through ticket 04's `build_default_pc_profile` + `write_pc_profile`, with a `RescanResult` that reports a profile-write failure (profile still returned in memory, like boot). No diffing/merge: ADR-0002's "diffed thereafter" is not implemented yet and is explicitly out of ticket 08's scope.
- `backend/tests/test_settings.py` — 49 hermetic tests (all paths injected; no real `~/.thera`). Backend pytest **435 → 484 green**; `node --test` **29 unchanged**.

**Honest scope / caveats:**

- Real `~/.thera/settings.json` / `~/.thera/pc_profile.json` writes are verified only through the injected path seam. Live Rescan and the HUD settings surface are pending a desktop session.
- No `src-tauri/` or `src/hud/` changes: the Rust/TS settings surface belongs to tickets 05/06, not 08. This ticket provides the Python file/API seam.
- No runtime consumer is wired yet for `vision_toggle`, `input_modes`, `vision_needed_popup_toggle`, or `voice_verbosity`. Ticket 14 (vision gate), the voice loop, and HUD tickets own that consumption; these values are stored and exposed, not silently acted on.
- `rescan_pc` is an action, not a stored flag. It does not clear ticket 04's capability cache; `CapabilityStore.clear()` remains available for a later settings action. Ticket 08's scope is the PC-Profile rebuild.
