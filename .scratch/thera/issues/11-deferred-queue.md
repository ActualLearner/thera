# 11: Deferred Queue + HUD queue panel

**Status:** implemented, hermetic — the HUD panel/queue mirror was already built in ticket 02; this ticket adds the real backend queue, auto-drain, voice/click cancel, and the sidecar snapshot feed. No live sidecar/audio session was exercised.
**Blocked by:** 02, 07

**What to build:**

- [x] FIFO queue, max 5, in-memory; auto-drains after the current ActionSequence
- [x] `Enqueue` while idle degrades to `Invoke`
- [x] HUD panel: queue visible + cancellable by click and voice ("forget the queued one")

## Delivered

- `backend/thera/queue/deferred.py` — the ticket's queue:
  - **Pure FSM (B6):** `reduce(state, event, now)` over `Idle / Executing` and
    `GoalSaid / SequenceStarted / SequenceFinished / TakeNext / CancelGoal /
    CancelLast`; every side effect (invoke, HUD snapshot) is applied by the
    caller after the reduce returns. `Idle` may hold pending work between the
    end of one sequence and the start of the drained next one.
  - **Tagged outcomes (B3):** `Queued / InvokeNow / Dropped / Dequeued /
    Cancelled / NothingToCancel / NothingQueued / NoChange`, with an
    exhaustive `match` + `assert_never` in `outcome_changes_snapshot` and a
    test that a future variant crashes instead of silently staling the HUD.
  - **Honest degradations:** asking to enqueue while genuinely idle returns
    `InvokeNow(reason="Thera was idle: enqueue degraded to Invoke")` and
    queues nothing; a sixth goal returns `Dropped` with the full-queue reason;
    blank/non-string goals and unknown cancel ids are labelled no-ops. If
    deferred work is already pending, a new goal joins the FIFO rather than
    jumping it.
  - **Thread-safe facade:** one lock serializes transitions + snapshot
    emission (audio thread enqueues, shell thread cancels, pipeline thread
    drains); ids are `g1, g2, …` and never reused. `last_outcome` exposes the
    reason to a bool-only caller (the ticket-10 seam).
  - **Click cancel:** `handle_command` parses the shell's
    `{"type":"cancel_goal","goal_id":"…"}` line into a typed command and
    applies `cancel(id)`; malformed commands degrade to
    `InvalidSidecarCommand(reason)`, never raise. Ticket 17 will move this
    hand parser onto the chosen schema library (B2).
  - **Voice cancel:** `parse_voice_command` recognises the narrow cancel
    grammar ("forget the queued one", "cancel the last queued task", case and
    punctuation tolerant) and `voice_cancel` drops the newest goal. Because
    the frozen `InterruptLabel` set has no cancel label, the audio/STT side
    checks this **before** `BargeInController.observe`; non-commands
    (`VoiceIgnored`) continue to the interrupt classifier untouched.
  - **HUD snapshot:** every accepted/cancelled/drained goal emits a typed
    `QueueSnapshot`; `frame()` is exactly the provisional sidecar wire shape
    `{"queue":[{id, goal}, …]}` already consumed by `src/hud/queue.js` and
    `src-tauri/src/ipc.rs`. No HUD file needed changing: ticket 02 built the
    panel, mirror, and click→`cancel_goal` plumbing.
- `backend/thera/execution/pipeline.py` — the automatic drain:
  - Each ActionSequence is bracketed by `deferred_queue.sequence_started()` /
    `sequence_finished()`, exactly where barge-in arms (so an `Enqueue` during
    execution lands while the queue is in `Executing`).
  - After a turn, `_drain` pops pending goals FIFO and invokes each through the
    normal plan/execute path (`handle_transcript`); drained results ride in
    `PipelineResult.drained` with their own HUD/chat/latency records. A goal
    that fails planning does not wedge the queue — the next one still runs.
  - `deferred_queue` is optional and validated: a partial seam is constructor
    misuse (`ValueError`), matching the existing endpointing/barge-in checks.
- `backend/thera/queue/__init__.py` — explicit exports.
- `backend/tests/test_deferred_queue.py` — 37 hermetic tests: every reducer
  branch, impossible-transition crashes, purity, FIFO/cap, idle→Invoke,
  overflow reason, click/voice cancel grammar, malformed sidecar commands,
  HUD wire frame, concurrent caps, outcome exhaustiveness, and Pipeline
  auto-drain (single, multiple FIFO, and drain-after-failed-goal).
- Ticket-10's `barge_in.py` was **not modified**; the composition is
  `BargeInController(..., enqueue=queue.enqueue)`, consuming the existing
  `DeferGoal` seam additively. `Enqueue` still never interrupts the sequence.

## Honest caveats / pending composition

- **No composition root still exists.** The app must construct one
  `DeferredQueue(emit=emit_snapshot)` where `emit_snapshot` writes
  `snapshot.frame()` as a JSON stdout line, pass it to
  `Pipeline(..., deferred_queue=queue)` and
  `BargeInController(..., enqueue=queue.enqueue)`, and feed sidecar stdin
  lines to `queue.handle_command`. Those calls are unit-tested; no Python
  sidecar entry point wires them together yet (same gap ticket 10 recorded).
- **No live audio tap.** Voice cancel is a transcript-level grammar awaiting
  the same missing barge-in audio/STT upstream as ticket 10. The grammar is
  deliberately narrow and only matches whole short utterances, so ordinary
  "cancel X and Y" instructions still reach the classifier.
- **HUD end-to-end was not run inside Tauri.** The wire frame is pinned on
  both sides (`QueueSnapshot.frame()` + `src-tauri/src/ipc.rs` tests), but no
  desktop session was available to click Cancel in a live webview.
- **No persistence:** in-memory only, cleared on restart (ADR-0003/open-question
  P2 #7).
- **Sequential by design:** a drained goal starts only after the previous
  ActionSequence finishes; no parallel queue execution (ADR-0003 out of scope).
- **Abort/Steer do not clear the queue.** They end the current sequence, so the
  auto-drain runs afterwards; queued goals stay visible and cancellable. This
  follows ADR-0003's "drains after each ActionSequence completes" wording — it
  was not separately re-litigated with the user.

## Merge note

Merged `integration/milestone-1` at ticket-15 (chat log) before reporting.
Both pipeline seams are kept: chat records wrap drained turns too, and the
queue shares the same ActionSequence bracket as barge-in.

Suite: **767 pytest / 42 node** green on the merged tip; `backend/thera/contracts.py` untouched (0 lines vs `main` and vs `integration/milestone-1`).
