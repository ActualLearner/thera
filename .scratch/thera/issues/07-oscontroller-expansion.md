# 07: OSController + Executor expansion

**Status:** implemented — branch `feat/ticket-07-oscontroller`; verified headlessly against injected runner/resolver seams (no real `xdotool`/`wmctrl`/`bash` run, no X display): pytest 392 / node 29 green, contracts untouched. Live tool runs pending a desktop session. PR next.
**Blocked by:** 00

**What to build:**

- [x] Single-threaded Executor, hooks, first-dispatch latency event
- [x] LinuxController tools beyond xdg-open: `xdotool`, `wmctrl`, `bash` (OSController policy-bounded), `gui_click` via the GroundingResolver
- [x] Escalation hook point for Tier 2 (milestone 2) — failures are reported, not repaired, until then

**Delivered:**

- `execution/linux.py` — fixed, deny-by-default action sets for `xdotool`
  (`key`, `type`, `mousemove`, `click`, `windowactivate`) and `wmctrl`
  (`activate`, `close`, `minimize`, `maximize`, `move`, `resize`);
  `bash` (`{"command": ...}`) bounded by `CommandPolicy`; `gui_click`
  resolves `target` (+ optional `window_hint`) through the injected
  `GroundingResolver`, then `xdotool mousemove <x> <y> click 1`.
- `execution/policy.py` — `CommandPolicy`, deny-by-default allow-list
  (`DEFAULT_BASH_ALLOWLIST`), rejects chaining/substitution/redirection and
  globbing; a denial is a `denied_by_policy` StepResult, never a shell escape.
- `execution/executor.py` — `on_escalation` hook, layered through `hooks()`,
  fired once with `(index, step, result)` on the step that stops the sequence.
  Milestone 1 records (`ExecutionReport`) and reports; no repair logic.
- Every tool maps missing binary (127/`tool_missing`), timeout (124/`timeout`),
  OS error and bad args to a failed `StepResult`; corrupt/partial grounding
  data claims nothing (`no_grounding`), and option-like `xdotool`/`wmctrl`
  data is rejected rather than parsed as flags.
- `planning/tier1.py` system prompt now documents the same wire shapes the
  controller accepts (single source of truth, no second undocumented shape).

**Not done (deliberately):**

- No live `xdotool`/`wmctrl`/`bash` invocation — this environment has no desktop
  session; the real-tool path is exercised only through the injected runner.
  The Rust/Tauri job is left to CI (local `cargo test` cannot link without GTK
  dev headers).
- No Tier-2 repair, Vision Gate, or HUD "Trying again" wiring; the
  `on_escalation` seam is the only milestone-2 hook point.
