/**
 * Thera HUD — state reduction.
 *
 * Pure, dependency-free logic that turns a stream of `HudEvent` messages into
 * the derived HUD view. Kept separate from any DOM code so `node --test` can
 * import it directly (see ../test/reduce.test.mjs).
 *
 * Mirrors `HudState` / `HudEvent` in backend/thera/contracts.py. Those types are
 * FROZEN: the string values below must match the enum exactly.
 */

/** @typedef {'listening'|'executing'|'trying_again'|'stopped'|'done'} HudStateValue */

/** The five states the HUD can show. Order matches contracts.py. */
export const HudStates = Object.freeze({
  LISTENING: 'listening',
  EXECUTING: 'executing',
  TRYING_AGAIN: 'trying_again',
  STOPPED: 'stopped',
  DONE: 'done',
});

/** Human-facing label + glyph for each state. */
export const STATE_PRESENTATION = Object.freeze({
  listening: { label: 'Listening', glyph: '●', tone: 'idle' },
  executing: { label: 'Executing', glyph: '▶', tone: 'busy' },
  trying_again: { label: 'Trying again', glyph: '↻', tone: 'warn' },
  stopped: { label: 'Stopped', glyph: '■', tone: 'halt' },
  done: { label: 'Done', glyph: '✓', tone: 'ok' },
});

/** Maximum log rows retained in memory (the HUD shows the tail). */
export const LOG_LIMIT = 200;

/**
 * The initial HUD view: idle, waiting for a wake word.
 * @returns {HudView}
 */
export function initialView() {
  return {
    state: HudStates.LISTENING,
    transcript: null,
    stepIndex: null,
    stepTotal: null,
    detail: null,
    log: [],
    deferred: [],
  };
}

/**
 * @typedef {object} HudView
 * @property {HudStateValue} state
 * @property {string|null} transcript   Most recent non-empty transcript.
 * @property {number|null} stepIndex    1-based step currently running.
 * @property {number|null} stepTotal    Total steps in the ActionSequence.
 * @property {string|null} detail       Latest free-text detail line.
 * @property {LogEntry[]} log           Append-only execution log (capped).
 * @property {DeferredItem[]} deferred  Placeholder for the Deferred Queue ticket.
 */

/**
 * @typedef {object} LogEntry
 * @property {number} seq
 * @property {number} at            Epoch ms the HUD observed the event.
 * @property {HudStateValue} state
 * @property {string} text          Rendered, human-readable line.
 */

/**
 * @typedef {object} DeferredItem
 * @property {string} id
 * @property {string} goal
 */

/**
 * Normalize a raw event (as it would arrive over IPC) into a HudEvent-shaped
 * plain object. Unknown extra fields are dropped; a missing `state` throws so a
 * malformed frame fails loudly rather than silently corrupting the view.
 *
 * @param {unknown} raw
 * @returns {{state: HudStateValue, transcript: string|null, step_index: number|null, step_total: number|null, detail: string|null}}
 */
export function normalizeEvent(raw) {
  if (raw === null || typeof raw !== 'object') {
    throw new TypeError(`HudEvent must be an object, got ${typeof raw}`);
  }
  const { state, transcript, step_index, step_total, detail } = /** @type {any} */ (raw);
  if (!isHudState(state)) {
    throw new TypeError(`HudEvent.state must be one of ${Object.values(HudStates).join(', ')}, got ${JSON.stringify(state)}`);
  }
  return {
    state,
    transcript: optionalString(transcript),
    step_index: optionalInt(step_index),
    step_total: optionalInt(step_total),
    detail: optionalString(detail),
  };
}

/** @param {unknown} v @returns {v is HudStateValue} */
export function isHudState(v) {
  return typeof v === 'string' && Object.prototype.hasOwnProperty.call(STATE_PRESENTATION, v);
}

function optionalString(v) {
  return typeof v === 'string' && v.length > 0 ? v : null;
}

function optionalInt(v) {
  return Number.isInteger(v) ? v : null;
}

/**
 * Human-readable one-line rendering of an event for the execution log.
 * @param {ReturnType<typeof normalizeEvent>} ev
 * @returns {string}
 */
export function renderLogLine(ev) {
  const parts = [STATE_PRESENTATION[ev.state].label];
  if (ev.step_index !== null && ev.step_total !== null) {
    parts.push(`step ${ev.step_index}/${ev.step_total}`);
  }
  // For the state that carries a transcript, quoting it is the useful part;
  // for execution states the detail line is what the user wants to read.
  if (ev.transcript !== null) parts.push(`“${ev.transcript}”`);
  if (ev.detail !== null) parts.push(ev.detail);
  return parts.join(' · ');
}

/**
 * Reduce one event into a new view. Pure: the input view is not mutated.
 *
 * Merge rules (see ticket 02):
 *  - `state` always takes the event's state.
 *  - `transcript` / `step_index` / `step_total` / `detail` are "sticky": an
 *    event that omits a field keeps the previously known value. A new
 *    transcript does NOT clear a running step counter, and vice versa, because
 *    the backend sends step fields only on executing events.
 *  - `step_index`/`step_total` reset to null when a fresh `executing` sequence
 *    starts at step 1, so stale counts from a previous run never leak.
 *  - every event appends one log row.
 *  - `deferred` is untouched here; the Deferred Queue is a later ticket.
 *
 * @param {HudView} view
 * @param {unknown} rawEvent
 * @param {() => number} [now] Clock for the log timestamp; defaults to Date.now.
 * @returns {HudView}
 */
export function reduce(view, rawEvent, now = Date.now) {
  const ev = normalizeEvent(rawEvent);

  // Starting a new executing sequence at step 1 clears a stale counter.
  const startsNewSequence =
    ev.state === HudStates.EXECUTING && ev.step_index === 1;

  const next = {
    state: ev.state,
    transcript: ev.transcript ?? view.transcript,
    stepIndex: ev.step_index ?? (startsNewSequence ? null : view.stepIndex),
    stepTotal: ev.step_total ?? (startsNewSequence ? null : view.stepTotal),
    detail: ev.detail ?? view.detail,
    log: view.log,
    deferred: view.deferred,
  };

  // A terminal state ends any in-flight step counter.
  if (ev.state === HudStates.DONE || ev.state === HudStates.STOPPED || ev.state === HudStates.LISTENING) {
    next.stepIndex = null;
    next.stepTotal = null;
  }

  const entry = {
    seq: view.log.length === 0 ? 1 : view.log[view.log.length - 1].seq + 1,
    at: now(),
    state: ev.state,
    text: renderLogLine(ev),
  };
  const log = view.log.length >= LOG_LIMIT
    ? [...view.log.slice(view.log.length - LOG_LIMIT + 1), entry]
    : [...view.log, entry];

  return { ...next, log };
}

/**
 * Reduce a whole sequence of events, optionally stamping each with a caller
 * supplied clock so tests are deterministic.
 *
 * @param {HudView} view
 * @param {unknown[]} events
 * @param {() => number} [now]
 * @returns {HudView}
 */
export function reduceAll(view, events, now = Date.now) {
  return events.reduce((acc, ev) => reduce(acc, ev, now), view);
}

/**
 * A short status line for the HUD header, e.g. "Executing · step 2/3".
 * @param {HudView} view
 * @returns {string}
 */
export function statusLine(view) {
  const base = STATE_PRESENTATION[view.state].label;
  if (view.stepIndex !== null && view.stepTotal !== null) {
    return `${base} · step ${view.stepIndex}/${view.stepTotal}`;
  }
  return base;
}
