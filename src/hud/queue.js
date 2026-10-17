/**
 * Thera HUD — Deferred Queue state.
 *
 * Pure, dependency-free logic for the HUD's Deferred Queue panel (ticket 02;
 * the queue itself is owned by the Agent Backend — ticket 11). The HUD only
 * mirrors what the backend reports (`queue` frames over the sidecar → shell
 * → `queue-event` channel) and lets the user cancel an item, which the shell
 * forwards to the backend on stdin.
 *
 * Queue shape:
 *   { seq: number,    running id counter (stable across snapshots)
 *     goals: [{id, goal}] }           FIFO: index 0 runs next
 *
 * Item ids are HUD-local and continue the `seq` counter even after a snapshot
 * replaces the list, so a cancel click can never hit the wrong row when the
 * backend bookkeeping lags the user by one frame.
 */

/** MAX 5 in flight (ticket 11: "FIFO queue, max 5, in-memory"). */
export const QUEUE_LIMIT = 5;

/**
 * The empty queue.
 * @returns {{seq: number, goals: Array<{id: string, goal: string}>}}
 */
export function emptyQueue() {
  return { seq: 0, goals: [] };
}

/**
 * A non-empty, trimmed goal string, or null if the item is unusable.
 * Never throws: blank junk from a malformed frame is skipped, not crashed on.
 * @param {unknown} goal
 * @returns {string|null}
 */
function usableGoal(goal) {
  if (typeof goal !== 'string') return null;
  const trimmed = goal.trim();
  return trimmed.length > 0 ? trimmed : null;
}

/**
 * Append one goal (FIFO). A full queue refuses the new goal (the backend
 * snapshot remains the source of truth), but the id counter still advances so
 * no id is ever reused.
 *
 * Pure; a blank goal throws (constructor misuse) — enqueueing from user
 * intent must be deliberate.
 *
 * @param {{seq: number, goals: Array<{id: string, goal: string}>}} queue
 * @param {string} goal
 * @returns {{seq: number, goals: Array<{id: string, goal: string}>}}
 */
export function enqueue(queue, goal) {
  const usable = usableGoal(goal);
  if (usable === null) {
    throw new TypeError(`enqueue requires a non-empty goal string, got ${JSON.stringify(goal)}`);
  }
  const seq = queue.seq + 1;
  if (queue.goals.length >= QUEUE_LIMIT) {
    return { seq, goals: queue.goals };
  }
  return { seq, goals: [...queue.goals, { id: `q${seq}`, goal: usable }] };
}

/**
 * Remove one goal by id. Best-effort: an unknown id is a no-op that returns
 * the same shape.
 * @returns {{seq: number, goals: Array<{id: string, goal: string}>}}
 */
export function cancelGoal(queue, id) {
  const goals = queue.goals.filter((item) => item.id !== id);
  return { seq: queue.seq, goals };
}

/**
 * Replace the whole list from a backend snapshot. Best-effort: a non-array
 * snapshot (malformed frame) leaves the current state untouched, blank items
 * are skipped rather than shown, and items without a usable id or a goal are
 * dropped — a row that cannot be cancelled-or-identified for cancellation must
 * never appear.
 *
 * Backend items arrive as `{id, goal}` with a backend-assigned id that the
 * HUD echoes back on cancel (see src-tauri/src/ipc.rs). Plain strings are
 * only ever produced by demo mode; they get HUD-local ids and their cancel
 * sends that id (the shell no-ops an unknown id backend-side).
 *
 * @param {{seq: number, goals: Array<{id: string, goal: string}>}} queue
 * @param {unknown} goals  array of {id, goal} | string; anything else is ignored
 * @returns {{seq: number, goals: Array<{id: string, goal: string}>}}
 */
export function snapshot(queue, goals) {
  if (!Array.isArray(goals)) return queue;
  let seq = queue.seq;
  const next = [];
  for (const raw of goals) {
    if (typeof raw === 'string') {
      const usable = usableGoal(raw);
      if (usable === null) continue;
      seq += 1;
      next.push({ id: `q${seq}`, goal: usable });
      if (next.length >= QUEUE_LIMIT) break;
    } else if (raw !== null && typeof raw === 'object') {
      const { id, goal } = raw;
      if (typeof id !== 'string' || id.length === 0) continue;
      const usable = usableGoal(goal);
      if (usable === null) continue;
      next.push({ id, goal: usable });
      if (next.length >= QUEUE_LIMIT) break;
    }
  }
  return { seq, goals: next };
}
