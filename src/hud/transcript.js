/**
 * Thera HUD — transcript grouping.
 *
 * Pure, dependency-free logic that turns the chat/audit record stream into
 * turns for the console transcript. The HUD never writes a record; it groups
 * what the backend already emitted.
 *
 * A turn is one committed `transcript` record plus the records that follow it
 * until the next transcript. The record stream is the source of truth:
 *
 *   transcript → plan → action* → verdict        (one goal)
 *   transcript → plan → action* → verdict        (next goal)
 *
 * Honesty rules:
 *   - a missing plan does not invent steps;
 *   - a missing verdict is `unknown`, never a guessed success;
 *   - the running step is only the one the HUD was told is running and that has
 *     no action record yet;
 *   - no duration is computed: the wire record does not carry one.
 */

/** @typedef {'partial'|'running'|'done'|'stopped'|'unknown'} TurnStatus */

/**
 * @typedef {object} Turn
 * @property {string} id
 * @property {string|null} goal
 * @property {number|null} at            Epoch seconds of the transcript record.
 * @property {boolean} provisional
 * @property {object|null} plan
 * @property {object[]} actions
 * @property {object|null} verdict
 * @property {object[]} vision
 * @property {TurnStatus} status
 * @property {number|null} stepTotal
 * @property {number|null} runningStep
 */

/** @returns {Turn} */
function newTurn(id, goal, at, provisional = false) {
  return {
    id,
    goal,
    at,
    provisional,
    plan: null,
    actions: [],
    verdict: null,
    vision: [],
    status: provisional ? 'partial' : 'unknown',
    stepTotal: null,
    runningStep: null,
  };
}

/**
 * Group records into turns, then fold the live view into the last turn.
 *
 * @param {Array<object>} records  chat records, oldest first
 * @param {{state?: string, transcript?: string|null, stepIndex?: number|null, stepTotal?: number|null}} [view]
 * @returns {Turn[]}
 */
export function buildTurns(records, view = {}) {
  /** @type {Turn[]} */
  const turns = [];
  /** @type {Turn|null} */
  let current = null;

  for (const record of records) {
    if (record.kind === 'transcript') {
      current = newTurn(
        `turn-${record.id}`,
        typeof record.text === 'string' && record.text.length > 0 ? record.text : null,
        typeof record.timestamp === 'number' ? record.timestamp : null,
      );
      turns.push(current);
      continue;
    }
    if (current === null) {
      current = newTurn(`turn-open-${record.id}`, null, null);
      turns.push(current);
    }
    switch (record.kind) {
      case 'plan':
        current.plan = record;
        break;
      case 'action':
        current.actions.push(record);
        break;
      case 'verdict':
        current.verdict = record;
        break;
      case 'vision':
        current.vision.push(record);
        break;
      default:
        // Unknown record kinds are not this module's to render; they were
        // rejected at ingest. Keep the turn and move on.
        break;
    }
  }

  const last = turns.length > 0 ? turns[turns.length - 1] : null;

  // Every turn's own verdict decides its status; the live view can only
  // describe the turn that is actually in flight (the last one).
  for (const turn of turns) {
    turn.stepTotal = stepTotalOf(turn);
    if (turn.verdict !== null) {
      turn.status =
        turn.verdict.succeeded === true
          ? 'done'
          : turn.verdict.succeeded === false
            ? 'stopped'
            : 'unknown';
    }
  }

  if (last && !last.provisional && last.verdict === null) {
    if (view.state === 'executing' || view.state === 'trying_again') {
      last.status = 'running';
    } else if (view.state === 'stopped') {
      last.status = 'stopped';
    }
  }
  if (last) last.runningStep = runningStepOf(last, view);

  // A live partial exists only while the microphone is still collecting it.
  // A stale `view.transcript` from an earlier turn is not a new partial.
  const partial =
    view.state === 'listening' &&
    typeof view.transcript === 'string' &&
    view.transcript.length > 0
      ? view.transcript
      : null;
  const lastGoal = last ? last.goal : null;
  if (partial !== null && partial !== lastGoal) {
    const turn = newTurn(`turn-partial-${turns.length}`, partial, null, true);
    turns.push(turn);
  }

  return turns;
}

/** The plan's step count, else the widest action's, else nothing. */
function stepTotalOf(turn) {
  if (turn.plan && Array.isArray(turn.plan.steps)) return turn.plan.steps.length;
  let total = null;
  for (const action of turn.actions) {
    if (Number.isInteger(action.stepTotal)) total = Math.max(total ?? 0, action.stepTotal);
  }
  return total;
}

/** The current step only if the HUD was told it is running and no record exists. */
function runningStepOf(turn, view) {
  if (turn.status !== 'running') return null;
  if (!Number.isInteger(view.stepIndex)) return null;
  const recorded = turn.actions.some((action) => action.stepIndex === view.stepIndex);
  return recorded ? null : view.stepIndex;
}

/**
 * The run-card header. Counts real records; never invents a duration.
 * @param {Turn} turn
 * @returns {string}
 */
export function turnTitle(turn) {
  switch (turn.status) {
    case 'partial':
      return 'partial · sentence not final';
    case 'running': {
      if (turn.runningStep !== null && turn.stepTotal !== null) {
        return `Running · step ${turn.runningStep} of ${turn.stepTotal}`;
      }
      return 'Running';
    }
    case 'done': {
      const count = turn.actions.length;
      return `Ran ${count} step${count === 1 ? '' : 's'}`;
    }
    case 'stopped': {
      if (turn.actions.length > 0 && turn.stepTotal !== null) {
        return `Stopped · ${turn.actions.length} of ${turn.stepTotal} steps`;
      }
      return 'Stopped';
    }
    default:
      return 'No verdict recorded';
  }
}

/**
 * One action's result, using only fields the record carries.
 * @param {{ok?: boolean|null, reason?: string|null, exitCode?: number|null}} action
 * @returns {string}
 */
export function actionOutcome(action) {
  if (action.ok === true) return 'ok';
  if (action.ok === null || action.ok === undefined) return 'outcome unavailable';
  if (typeof action.reason === 'string' && action.reason.length > 0) return action.reason;
  if (Number.isInteger(action.exitCode)) return `exit ${action.exitCode}`;
  return 'failed';
}

/**
 * The short argument line for a step: the command, the target, or compact JSON.
 * @param {unknown} args
 * @returns {string}
 */
export function formatArgs(args) {
  if (args === null || typeof args !== 'object' || Array.isArray(args)) return '';
  if (typeof args.command === 'string' && args.command.length > 0) return args.command;
  if (typeof args.target === 'string' && args.target.length > 0) return args.target;
  if (typeof args.path === 'string' && args.path.length > 0) return args.path;
  try {
    return JSON.stringify(args);
  } catch {
    return '';
  }
}

/**
 * The run-card rows for one turn: every executed action, plus the plan steps
 * that were not reached while a turn is running or stopped.
 *
 * Nothing is invented. A row's state comes from its action record; a plan
 * step with no action record is `pending` and its outcome is `not run`. A
 * finished turn shows only what actually ran — a missing action is not
 * evidence that a step ran. An action without a recorded step index sorts
 * after the plan's steps and never claims a plan index.
 *
 * @param {Turn} turn
 * @returns {Array<{index: number, tool: string, args: string, state: 'done'|'failed'|'running'|'pending'|'unknown', outcome: string}>}
 */
export function turnSteps(turn) {
  /** @type {Array<{index: number, tool: string, args: string, state: 'done'|'failed'|'running'|'pending'|'unknown', outcome: string}>} */
  const rows = [];
  const seen = new Set();

  const planSteps = turn.plan && Array.isArray(turn.plan.steps) ? turn.plan.steps : null;

  for (const action of turn.actions) {
    let index;
    if (Number.isInteger(action.stepIndex)) {
      index = action.stepIndex;
      seen.add(index);
    } else {
      // No recorded step index: sort after the real plan steps, and never
      // claim one — the fallback must not suppress a plan row.
      index = (planSteps !== null ? planSteps.length : 0) + rows.length + 1;
    }
    rows.push({
      index,
      tool: action.tool ?? 'unknown tool',
      args: formatArgs(action.args),
      state: action.ok === true ? 'done' : action.ok === false ? 'failed' : 'unknown',
      outcome: actionOutcome(action),
    });
  }

  const showUnreached = turn.status === 'running' || turn.status === 'stopped';
  if (planSteps !== null && showUnreached) {
    planSteps.forEach((step, i) => {
      const index = i + 1;
      if (seen.has(index)) return;
      const running = turn.status === 'running' && turn.runningStep === index;
      rows.push({
        index,
        tool: step.tool ?? 'unknown tool',
        args: formatArgs(step.args),
        state: running ? 'running' : 'pending',
        outcome: running ? 'running' : 'not run',
      });
    });
  }

  return rows.sort((a, b) => a.index - b.index);
}

/**
 * The plain-language outcome line under a turn.
 * @param {Turn} turn
 * @returns {string|null}
 */
export function turnOutcome(turn) {
  if (turn.verdict === null) return null;
  if (turn.verdict.succeeded === true) return turn.verdict.detail ?? 'Completed.';
  if (turn.verdict.succeeded === false) return turn.verdict.detail ?? 'failed (no detail)';
  return 'outcome unavailable';
}

/**
 * The latest vision state line, or null. Vision is a state change, not a step.
 * @param {Turn} turn
 * @returns {string|null}
 */
export function turnVision(turn) {
  if (turn.vision.length === 0) return null;
  const record = turn.vision[turn.vision.length - 1];
  if (record.message) return record.message;
  if (record.active === true) return 'Vision is active';
  if (record.active === false) return record.reason ?? 'vision blocked';
  return 'vision state unavailable';
}
