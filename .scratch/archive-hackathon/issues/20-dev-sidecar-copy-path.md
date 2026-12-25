# 20: Dev sidecar stand-in — repo-root resolution survives the `tauri dev` copy

**Status:** implemented on feat/ticket-20-dev-sidecar-path (not merged)
**Blocked by:** none
**Source:** user runbook run 2026-10-26 ~17:16: HUD stuck "Agent Backend exited (code Some(0), signal None) — restart 1/5 … 5/5" during `npm run tauri dev`.

## Root cause (driver-verified, reproduce command below)

1. `tauri dev` does **not** execute `src-tauri/binaries/thera-backend-x86_64-unknown-linux-gnu`.
   tauri-build copies the externalBin into the build profile dir and
   tauri-plugin-shell resolves the spawn path relative to the shell's own
   **`current_exe`** dir (`relative_command_path` in tauri-plugin-shell
   2.5.0): the spawned file is the **copy** at
   `src-tauri/target/debug/thera-backend`.
2. The stand-in computes `ROOT` as 3×`dirname "$0"` — correct only for the
   original `src-tauri/binaries/<triple>` placement. From
   `src-tauri/target/debug/`, 3 dirnames up is `src-tauri`, so
   `backend/scripts/thera_backend.py` (and `fake_backend.py`) are "not found".
3. The fallback path then does `echo "thera-backend placeholder: no real or
   fake backend found" >&2; sleep 5; exit 0`.

Observed consequence: the sidecar exits cleanly (code 0) every ~6s with no
boot lines → the supervisor's restart cap (ticket 02, MAX_CONSECUTIVE
FAILURES = 5) fires → HUD "Stopped" forever. Note this is *not* the stdin
protocol loop: held-open pipe + direct repo placement keeps the real backend
alive (15s probe, elapsed exactly = pipe lifetime).

Reproduce (before the fix), from the repo root:

```bash
src-tauri/target/debug/thera-backend 2>&1 | head -3   # → "placeholder: no real…", EXIT=0
```

## What to build

1. **Stand-in repo-root resolution that survives any placement**: resolve the
   script's own directory to an absolute path, then walk upward (bounded,
   POSIX sh) looking for the marker `backend/scripts/thera_backend.py`.
   Use the found repo root for `REAL`/`FAKE`/`PY`/`PYTHONPATH` exactly as
   today (venv python preferred, `python3` fallback, `$@` passthrough,
   REAL before FAKE). If no root is found (truly foreign placement), keep the
   honest fallback line + `sleep 5` + exit 0, wording now including the
   searched state.
2. **A debug hook for hermetic regression testing**: when env
   `THERA_BACKEND_PRINT_ROOT=1`, the script prints the resolved repo root
   (or the literal `NOT_FOUND`) and exits immediately. The fallback path
   (incl. its sleep) is unchanged without the hook.
3. **Regression test** (backend pytest, hermetic): run a copy of the stand-in
   placed imitating the real `tauri dev` spawn shape — a nested dir ≥3 levels
   deep **inside** the repo (e.g. `<repo>/src-tauri/target/debug/simXX/`) —
   and assert the resolved root equals the repo root; plus the negative case
   (a copy in a foreign temp tree → `NOT_FOUND`). The test must create the
   copies in tmp_path-shaped trees, never mutate the repo tree's copies.
4. Runbook §3 wording refresh (one or two sentences): `tauri dev` runs the
   *copied* stand-in from the cargo target dir; the stand-in locates the repo
   by upward search. Update the "First run seeds…" claim only if touched.

## Acceptance criteria

- Driver-faithful spawn simulation passes: after rebuild of the stand-in,
  copy it to `src-tauri/target/debug/thera-backend`, spawn with an idle
  (held-open, never-written) stdin pipe, stdout/stderr piped → boot lines
  appear (`classifier: DEGRADED …`, `real backend up — serving sidecar protocol`)
  and the process is still alive and silent-ready after 10s (no exit).
- New pytest covers both placements hermetically and passes; full suite
  (pytest/node/mypy) green; `contracts.py` 0-line diff; **zero Rust diff**
  (Rust and tauri.conf.json unchanged).
- The old placement (`src-tauri/binaries/<triple>` executed directly) still
  works identically — the walk finds the repo root from there too.

## Out of scope

- Graceful-shutdown signaling differences; stdin protocol; Tauri config
  changes; PyInstaller packed-binary bundling.

## Implementation note

Landed on `feat/ticket-20-dev-sidecar-path` in one commit:

- The stand-in (`src-tauri/binaries/thera-backend-x86_64-unknown-linux-gnu`)
  resolves its own dir via `cd "$(dirname "$0")" && pwd` and walks up at most
  8 levels looking for `backend/scripts/thera_backend.py` (or the fake
  fallback's own marker, so old checkouts keep the fake path). With the
  `THERA_BACKEND_PRINT_ROOT=1` debug hook it prints the resolved root or the
  literal `NOT_FOUND` and exits 0 before any exec decision; without the hook
  its REAL→FAKE→placeholder ordering (venv python preferred, `python3`
  fallback, `$@` passthrough, `PYTHONPATH=ROOT/backend`), `sleep 5` and exit
  0 are unchanged, and the placeholder wording now reports the searched
  start dir.
- New hermetic pytest file `backend/tests/test_sidecar_entry.py` covers the
  regression (copy in `src-tauri/target/debug/sim<rand>/` → resolved root =
  worktree root), the negative case (foreign tmp dir → `NOT_FOUND`), and a
  driver-faithful spawn (copy at `src-tauri/target/debug/thera-backend`,
  stdin=/dev/null → real backend keyless, honest `DEGRADED` degradation,
  never the placeholder). Runbook §3 now mentions the target-dir copy and the
  upward search. Rust and `tauri.conf.json` untouched.
