# 14: Vision gate + screenshot tool

**Status:** done (branch `feat/ticket-14-vision-gate`) — pytest **801** at the
merged tip (764 before absorbing ticket-11; 34 backend + 13 HUD tests added
here) · node 55 · contracts 0 lines. Hermetic decision/tool seams + HUD render
surface; **real screen capture unverified** (no display session) and the tool
is not wired into a Tier-2 controller (Tier 2 is milestone 2).
**Blocked by:** 06, 08

**What to build:**

- [x] Tier-2-only `screenshot` tool; requires `no_grounding` first (ADR-0005/0006)
- [x] Global toggle, default off, cost disclosed on enable; when off + needed: "The app 'figma' is a canvas app and doesn't support accessibility. Please turn on vision for actions on it."
- [x] Optional Vision-Needed popup (itself toggleable); HUD "👁 Vision" indicator while active

**Built:**

- `backend/thera/vision/gate.py` — pure `decide_vision(grounding, settings, …)`
  returning the B3 union `Allowed | Blocked(reason, message, popup)`. Tier 1 is
  refused outright; `None` grounding (no attempt) is refused; `found=True`
  is `not_needed`; only `GroundingResult(found=False)` + `vision_toggle=true`
  reaches `Allowed`. `VisionBlockedReason` is the structured degradation tag.
  `enable_vision(store)` flips the ticket-08 `vision_toggle` and returns the
  cost disclosure (`VISION_COST_DISCLOSURE`, A5-labelled design target) with
  the write result.
- `backend/thera/vision/screenshot.py` — `ScreenshotTool` with injected
  `capture()` and `locate(frame, target)` seams. Outcomes are the closed
  `VisionLocated | VisionBlocked | VisionFailed` union. A capture failure,
  empty frame, locator failure/exception, or garbage locator output is a
  labelled `vision_capture_failed` / `vision_not_located` degradation — no
  pixels are fabricated and no point is guessed. Bad step arguments degrade
  (`bad_args`); only wrong-tool / wrong-typed call-site inputs raise.
- `backend/thera/vision/notice.py` — `VisionNotice` (active, structured reason,
  honest message, app, popup opt-in, target) and its chat-field mapping.
- `backend/thera/chatlog.py` — additive `VisionRecord` (`kind="vision"`) in the
  closed chat union, so the HUD receives gate decisions over the existing
  ticket-15 chat frame (no Rust/IPC change).
- `src/hud/vision.js` + `src/hud/vision.css` — render-only indicator/popup:
  newest vision record wins; `👁 Vision` shows while `active`; the popup shows
  only for an inactive `vision_disabled` record with the backend's `popup`
  opt-in, and is dismissible. `src/hud/app.js` gained one import and one render
  call; `src/hud/index.html` one stylesheet link.
- Tests: `backend/tests/test_vision_gate.py` (34) + `test/vision.test.mjs`
  (13, including the render-only indicator/popup path against a minimal fake
  DOM). Existing evidence extended: `test_chatlog.py`'s exhaustive-union test
  now covers `VisionRecord`, and `chat.test.mjs`'s canonical-kind list includes
  `vision`.

**Honest scope / caveats:**

- **Real capture never ran.** There is no display session here, so the real
  screenshot backend does not exist yet; only the decision logic and the
  injected seams are verified. A live capture implementation still needs
  grim/gnome-screenshot (or X11) + a display session, and a real vision locator
  call.
- **No production `VisionRecord` producer.** `ChatLog.vision` has no
  milestone-1 producer: the Tier-2 controller that would feed it does not
  exist yet. Today only `backend/scripts/fake_backend.py` emits vision
  records, which keeps the HUD indicator/popup exercisable and the record
  contract pinned; the disclosure, not a wiring claim.
- **No Tier-2 controller wiring.** Milestone 1 has no Tier 2, so `ScreenshotTool`
  is the seam the future controller calls; `LinuxController` still reports
  `screenshot` as `unsupported_tool`. This ticket touches `src-tauri` nowhere
  (the chat relay was already opaque).
- **HUD indicator/popup is render logic only.** It is wired to the chat stream
  and unit-tested headlessly; it has not been rendered in a live Tauri window.
- **Cost figure:** ~1–2 s/action is ADR-0005's design target, explicitly not
  measured in this repo.
