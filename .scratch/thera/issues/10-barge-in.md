# 10: Barge-in — interrupt classifier → Abort / Steer / Ignore

**Status:** implemented, hermetic — real barge-in audio and the hosted classifier were not exercised; latency numbers are design targets, not measurements
**Blocked by:** 03, 07

**What to build:**

- [x] During execution, barge-in audio → `ClassifierClient` → `abort/steer/enqueue/ignore` (<100ms, target ~30ms)
- [x] `Abort`: kill current step, leave state as-is, no undo. `Steer`: abort + replan. `Ignore`: nothing

`Enqueue` is ticket 11. Thresholds calibrated after milestone-1 measurement (ADR-0003).

## Delivered

- `backend/thera/interrupts/barge_in.py` — the ticket's decision layer:
  - **Tagged union** (B3): `InterruptDecision` base with `Abort / Steer / Enqueue / Ignore`; label mapping and effect selection are exhaustive `match` + `assert_never` (pinned by a test with a future variant).
  - **Pure lifecycle FSM** (B6): `reduce(state, event, now)` over `Idle / Running / Interrupted` and `ExecutionStarted / ExecutionCompleted / BargeIn`. Effects are returned, never applied inside the reducer. Impossible transitions (`start while running`, `complete while idle`, `start straight out of interrupted`) raise `AssertionError` (B5).
  - **`BargeInController`** classifies through the existing ticket-03 client seam (`classify_interrupt`, or `classify_interrupt_detailed` for measured latency/raw reasons — no new transport). While idle it does not call the classifier. `Abort`/`Steer` trip the shared abort latch; `Steer` carries the new transcript for the pipeline's replan. A slow observation that lands after the execution changed is dropped rather than aborting a different sequence.
  - **Degradation, never fabrication:** a dead transport, HTTP/unparseable failure, degraded verdict, non-`InterruptLabel` answer, non-`InterruptVerdict`, or malformed/blank transcript all become `Ignore(reason=…, degraded=True)`. A degraded answer that names `abort` is still `Ignore`. The sequence keeps running.
  - **`Enqueue` seam is ticket 11, honestly unapplied:** the effect is `DeferGoal(transcript)`; an optional `enqueue` hook can be injected, otherwise the outcome says `enqueued=False` with a detail naming ticket 11. Nothing is queued in this ticket.
  - **No invented thresholds:** ADR-0003 fixes the label set; the classifier's label is authoritative and no confidence cut-off was added. Calibration remains the post-measurement task.
- `backend/thera/execution/abort.py` — `AbortToken`: one-shot, thread-safe latch with an injected `kill` callback. A missing/failed kill path still latches, so the executor stops at the next step boundary and nothing raises into the audio path.
- `backend/thera/execution/executor.py` — optional `abort_token`; checked before and after every step. `ExecutionReport.aborted`; an aborted run is not `succeeded`, does not set `failed_step`, and never fires the Tier-2 escalation hook (user intent ≠ failure).
- `backend/thera/execution/linux.py` — `PopenRunner` (default) keeps the live process so `LinuxController.kill_current_step()` can terminate an in-flight step; the spawn function is injectable and the kill path is tested with a fake process. Injected runners without `kill` honestly report `False`.
- `backend/thera/execution/pipeline.py` — execution is bracketed by the barge-in lifecycle. `Abort` stops with partial results intact (no undo, HUD `stopped`); `Steer` stops the old sequence and replans/re-executes from the barge-in transcript (bounded to 5 replans); `Enqueue`/`Ignore` never interrupt. `PipelineResult.interrupt` carries the terminal decision. A pipeline with barge-in rejects an executor that does not share its abort latch.
- `backend/tests/test_barge_in.py` — 65 hermetic tests: label mapping + exhaustiveness, every FSM state/event combination and the invariant crashes, purity, all four effects, degradation paths, idle/terminal/race behaviour, constructor misuse, abort-latch semantics, executor abort/no-escalation, `PopenRunner` in-flight kill and timeout, and pipeline abort/steer/enqueue/ignore/runaway-steer integration.

## Honest caveats / pending a desktop session

- **No barge-in audio tap exists yet.** The classifier seam is transcript-in (`observe(transcript)`); the audio capture / ring buffer / streaming-STT partial that feeds it is the missing upstream piece. No microphone, PCM, or STT streaming is exercised here.
- **No measured latency.** `<100ms` (target `~30ms`) is the ADR-0003 design target, not a measurement; ticket 03's classifier p50/p99 still needs a real `TYPESAFE_API_KEY`. When the detailed client seam supplies `latency_ms`, the controller emits an `interrupt_classify` record; the frozen-contract-only path reports `None` instead of inventing a number.
- **No real process kill was exercised.** The `PopenRunner` kill path is tested with a fake `Popen` (events, no sleep/spawn); a desktop session should verify that killing a real `bash`/`xdotool` child unblocks `communicate()` and reports a negative exit code. The kill terminates the direct child only — a `bash -c` grandchild can outlive it (process-group cleanup is a follow-up, not claimed).
- **Steer replans synchronously after the abort**, on the pipeline thread, using the existing Tier-1 planner. The barge-in transcript is assumed already transcribed. If the replan is low-confidence or the planner fails, the turn stops with `stopped` (no Tier-2 repair exists yet).
- **Barge-in during Tier-1 planning or Tier 2 is not handled** — the FSM is armed only around execution, which is what the ticket scopes. Tier 2 is not built.
- **`Enqueue` is deliberately not implemented** (ticket 11); the hook is the seam, and the unapplied outcome is explicit.
- **No composition root exists in this ticket.** The app must build one `AbortToken(kill=linux_controller.kill_current_step)` and pass it to both `Executor(..., abort_token=token)` and `BargeInController(..., abort_token=token)`; `Pipeline` rejects a mismatched pair. There is no Python sidecar entry point in the repo yet, so this wiring is documented rather than exercised end to end.
- No `src-tauri/` or `src/hud/` changes; no frozen-contract changes.

Suite: backend **532 → 597 green** for this ticket's diff; after merging the latest `integration/milestone-1` tip (tickets 12/13) the combined branch is **709 green**; `node --test` **29 unchanged**; `backend/thera/contracts.py` untouched.
