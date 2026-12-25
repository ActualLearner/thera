# 07: OSController + Executor expansion

**Status:** done (PR #9, merge `52fc3e4`, 2026-10-19) — rounds 1–3 closed. pytest 435 / node 29 / 0 contract lines. **Pending a desktop session** for real `xdotool`/`wmctrl` exercise; all real-tool paths only verified through the injected runner seam.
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
  The accepted grammar is exactly "bare allow-listed command word, then plain
  args": leading `NAME=value` assignments and path-qualified heads (`/bin/echo`,
  `./echo`, `sub/echo`) are denied, and control characters (including NUL) are
  refused at the policy layer. Allow-list entries are validated at construction
  (bare names only; interpreter/forwarder heads such as `sh`, `env`, `awk` are
  constructor misuse). The `bash` tool runs with a bash-only sanitized `PATH`
  (`/usr/bin:/bin:/usr/local/bin`) and drops `BASH_ENV`/`ENV`/`CDPATH`/
  `LD_PRELOAD`/`LD_AUDIT`, and it executes exactly the stripped text it
  validated (audit identity).
- `execution/executor.py` — `on_escalation` hook, layered through `hooks()`,
  fired once with `(index, step, result)` on the step that stops the sequence.
  Milestone 1 records (`ExecutionReport`) and reports; no repair logic.
- Every tool maps missing binary (127/`tool_missing`), timeout (124/`timeout`),
  OS error and bad args to a failed `StepResult`; corrupt/partial grounding
  data claims nothing (`no_grounding`), and option-like `xdotool`/`wmctrl`
  data is rejected rather than parsed as flags. `_invoke` also catches the
  `ValueError` CPython raises for an argv containing NUL (POSIX exec cannot
  take one), so no driver error escapes the controller.
- `planning/tier1.py` system prompt now documents the same wire shapes the
  controller accepts (single source of truth, no second undocumented shape).

**Not done (deliberately):**

- No live `xdotool`/`wmctrl` invocation — this environment has no desktop
  session; those real-tool paths are exercised only through the injected runner.
  The `bash` policy was probed through the real `bash -c` runner with
  allow-listed commands only (`echo`, `date`); every denied probe was refused
  before a process was spawned. The Rust/Tauri job is now a real CI job
  (H-C, 2026-10-25: `cargo check --all-targets` + `cargo test` with the GTK
  dev headers installed on the runner); at the time of this ticket local
  `cargo test` could not link without those headers.
- No Tier-2 repair, Vision Gate, or HUD "Trying again" wiring; the
  `on_escalation` seam is the only milestone-2 hook point.
