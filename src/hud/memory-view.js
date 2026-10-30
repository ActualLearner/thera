/**
 * Thera HUD — Memory page view model.
 *
 * Pure, dependency-free logic over the backend's `memory` frame
 * (`memory_frame` in `backend/thera/composition.py`). Kept separate from the
 * DOM so `node --test` can import it directly (see ../test/memory-view.test.mjs).
 *
 * The honesty rule is the whole design here: the store records a transcript,
 * the planned steps, and the step results. It does **not** record a turn
 * verdict, an elapsed time, or a confidence the model did not emit. So a row's
 * tag is derived from the recorded results and says exactly that; a plan step
 * with no result is `not run`; an unreadable store is unavailable, never an
 * empty log.
 */

import { formatArgs } from './transcript.js';

/** How many rows the HUD asks the backend for in one page. */
export const EPISODE_LIMIT = 200;

const WEEKDAYS = [
  'Sunday',
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

/** @param {unknown} value */
function isFiniteNumber(value) {
  return typeof value === 'number' && Number.isFinite(value);
}

/** @param {unknown} value */
function asArray(value) {
  return Array.isArray(value) ? value : [];
}

/** Group thousands without relying on the host locale. */
function groupThousands(value) {
  const digits = String(Math.trunc(Math.abs(value)));
  let out = '';
  for (let i = 0; i < digits.length; i += 1) {
    if (i > 0 && (digits.length - i) % 3 === 0) out += ',';
    out += digits[i];
  }
  return value < 0 ? `-${out}` : out;
}

function startOfLocalDay(timestamp) {
  const date = new Date(timestamp * 1000);
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
}

/**
 * The local clock for one stored timestamp (`HH:MM`), or `--:--` when the
 * store did not carry a usable one.
 * @param {unknown} timestamp seconds since the epoch
 * @returns {string}
 */
export function episodeTime(timestamp) {
  if (!isFiniteNumber(timestamp)) return '--:--';
  const date = new Date(timestamp * 1000);
  if (Number.isNaN(date.getTime())) return '--:--';
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}

/** A stable local day key (`YYYY-MM-DD`), or null for an unusable timestamp. */
export function dayKey(timestamp) {
  if (!isFiniteNumber(timestamp)) return null;
  const date = new Date(timestamp * 1000);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(
    date.getDate(),
  ).padStart(2, '0')}`;
}

/**
 * The day-group label: Today, Yesterday, the weekday for the last week, then
 * a short date (with the year when it differs from `now`).
 * @param {unknown} timestamp
 * @param {number} now seconds since the epoch
 * @returns {string}
 */
export function dayLabel(timestamp, now) {
  if (!isFiniteNumber(timestamp)) return 'Unknown day';
  const day = startOfLocalDay(timestamp);
  const today = startOfLocalDay(now);
  const oneDay = 86_400_000;
  const date = new Date(day);
  // Rounded day distance, not exact-start arithmetic: a DST-shortened
  // 23-hour day is still yesterday, and a 25-hour one is still today + 1.
  const diffDays = Math.round((today - day) / oneDay);
  if (diffDays === 0) return 'Today';
  if (diffDays === 1) return 'Yesterday';
  if (diffDays > 1 && diffDays < 7) return WEEKDAYS[date.getDay()];
  const label = `${MONTHS[date.getMonth()]} ${date.getDate()}`;
  return date.getFullYear() === new Date(now * 1000).getFullYear()
    ? label
    : `${label}, ${date.getFullYear()}`;
}

/**
 * Group newest-first episodes into day sections, preserving the backend's
 * order. Empty groups never exist because they are built from real rows.
 * @param {Array<object>} episodes
 * @param {number} now seconds since the epoch
 * @returns {Array<{key: string, label: string, episodes: Array<object>}>}
 */
export function groupEpisodes(episodes, now) {
  const groups = [];
  const byKey = new Map();
  for (const episode of asArray(episodes)) {
    const key = dayKey(episode?.timestamp) ?? 'unknown';
    let group = byKey.get(key);
    if (group === undefined) {
      group = {
        key,
        label: key === 'unknown' ? 'Unknown day' : dayLabel(episode.timestamp, now),
        episodes: [],
      };
      byKey.set(key, group);
      groups.push(group);
    }
    group.episodes.push(episode);
  }
  return groups;
}

/** Case-insensitive transcript filter. A blank query keeps every row. */
export function filterEpisodes(episodes, query) {
  const needle = typeof query === 'string' ? query.trim().toLowerCase() : '';
  if (needle === '') return asArray(episodes);
  return asArray(episodes).filter((episode) => {
    const text = typeof episode?.transcript === 'string' ? episode.transcript : '';
    return text.toLowerCase().includes(needle);
  });
}

/**
 * Split text into plain and highlighted segments for every literal,
 * case-insensitive occurrence of `query`. No regex: a `.` in the query is a
 * dot, not a wildcard.
 * @param {unknown} text
 * @param {unknown} query
 * @returns {Array<{text: string, match: boolean}>}
 */
export function highlightSegments(text, query) {
  if (typeof text !== 'string' || text.length === 0) return [];
  const needle = typeof query === 'string' ? query.trim() : '';
  if (needle === '') return [{ text, match: false }];
  const lowerText = text.toLowerCase();
  const lowerNeedle = needle.toLowerCase();
  const parts = [];
  let cursor = 0;
  for (;;) {
    const found = lowerText.indexOf(lowerNeedle, cursor);
    if (found === -1) break;
    if (found > cursor) parts.push({ text: text.slice(cursor, found), match: false });
    parts.push({ text: text.slice(found, found + needle.length), match: true });
    cursor = found + needle.length;
  }
  if (cursor < text.length) parts.push({ text: text.slice(cursor), match: false });
  return parts.length === 0 ? [{ text, match: false }] : parts;
}

/** The quote line. An absent transcript is labelled, never filled in. */
export function quoteOf(transcript) {
  if (typeof transcript !== 'string' || transcript.length === 0) {
    return '“(no transcript recorded)”';
  }
  return `“${transcript}”`;
}

/**
 * The row tag, derived only from the recorded step results.
 * @param {object} episode
 * @returns {{tag: string, tone: 'ok'|'warn'|'stop', detail: string}}
 */
export function episodeOutcome(episode) {
  const steps = asArray(episode?.steps);
  const results = asArray(episode?.results);

  if (steps.length === 0) {
    return {
      tag: 'no actions',
      tone: 'stop',
      detail: 'No action sequence was recorded for this turn.',
    };
  }
  if (results.length === 0) {
    return {
      tag: 'not run',
      tone: 'stop',
      detail:
        'The plan was recorded, but no step result was written. Nothing is claimed about whether it ran.',
    };
  }

  const unknownIndex = results.findIndex(
    (result) => result?.ok !== true && result?.ok !== false,
  );
  if (unknownIndex !== -1) {
    const result = results[unknownIndex] ?? {};
    return {
      tag: 'outcome unavailable',
      tone: 'stop',
      detail: `Step ${unknownIndex + 1} (${toolOf(result, steps[unknownIndex])}) has no recorded outcome.`,
    };
  }

  const failingIndex = results.findIndex((result) => result?.ok === false);
  if (failingIndex !== -1) {
    const result = results[failingIndex] ?? {};
    const why =
      typeof result.reason === 'string' && result.reason.length > 0
        ? result.reason
        : Number.isInteger(result.exit_code)
          ? `exit ${result.exit_code}`
          : 'no reason recorded';
    // A recorded failure with exit 0 (or no usable exit code) is `failed`:
    // "exit 0" would read as success while the row says otherwise. A
    // negative code is a real signal exit and keeps its `exit -N` label.
    const usableExit = Number.isInteger(result.exit_code) && result.exit_code !== 0;
    const tag = usableExit ? `exit ${result.exit_code}` : 'failed';
    return {
      tag,
      tone: 'warn',
      detail: `Step ${failingIndex + 1} (${toolOf(result, steps[failingIndex])}) did not succeed: ${why}.`,
    };
  }

  if (results.length < steps.length) {
    return {
      tag: 'partial',
      tone: 'warn',
      detail: `Only ${results.length} of ${steps.length} planned steps were executed; the rest have no recorded result.`,
    };
  }

  return {
    tag: 'all ok',
    tone: 'ok',
    detail: 'Every recorded step exited zero.',
  };
}

/** The short count line beside the tag. Never a duration. */
export function episodeMeta(episode) {
  const steps = asArray(episode?.steps).length;
  const results = asArray(episode?.results).length;
  if (steps === 0) {
    return results > 0 ? `${results} step${results === 1 ? '' : 's'}` : 'no steps';
  }
  if (results > steps) {
    return `${results} step${results === 1 ? '' : 's'}`;
  }
  if (results < steps) return `${results} of ${steps} steps`;
  return `${steps} step${steps === 1 ? '' : 's'}`;
}

function toolOf(result, step) {
  if (typeof result?.tool === 'string' && result.tool.length > 0) return result.tool;
  if (typeof step?.tool === 'string' && step.tool.length > 0) return step.tool;
  return 'unknown tool';
}

function outcomeOfResult(result) {
  if (result?.ok === true) return 'ok';
  if (result?.ok === false) {
    if (typeof result.reason === 'string' && result.reason.length > 0) return result.reason;
    if (Number.isInteger(result.exit_code)) return `exit ${result.exit_code}`;
    return 'failed';
  }
  return 'outcome unavailable';
}

function stepRow(index, step, result) {
  const tool = toolOf(result, step);
  const args = formatArgs(result?.args ?? step?.args);
  if (result === undefined || result === null) {
    return { index, tool, args, outcome: 'not run', ok: null };
  }
  return {
    index,
    tool,
    args,
    outcome: outcomeOfResult(result),
    ok: result.ok === true ? true : result.ok === false ? false : null,
  };
}

/**
 * The dialog's real action list: every planned step, then any result that has
 * no planned step. A planned step with no result is `not run`.
 * @param {object} episode
 * @returns {Array<{index: number, tool: string, args: string, outcome: string, ok: boolean|null}>}
 */
export function episodeSteps(episode) {
  const steps = asArray(episode?.steps);
  const results = asArray(episode?.results);
  const rows = [];
  for (let i = 0; i < steps.length; i += 1) {
    rows.push(stepRow(i + 1, steps[i], results[i]));
  }
  for (let i = steps.length; i < results.length; i += 1) {
    rows.push(stepRow(i + 1, results[i], results[i]));
  }
  return rows;
}

/** Human-readable bytes, or null when the store did not report a size. */
export function formatBytes(bytes) {
  if (!isFiniteNumber(bytes) || bytes < 0) return null;
  // Round after picking the unit: 1023.6 B is "1 KB", not "1024 B", and
  // 1023.999 KB is "1.0 MB", not "1024 KB".
  const b = Math.round(bytes);
  if (b < 1024) return `${b} B`;
  const kb = Math.round(bytes / 1024);
  if (kb < 1024) return `${kb} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** `1 episode` / `6 episodes`. */
export function episodePlural(count) {
  return `${count} episode${count === 1 ? '' : 's'}`;
}

function projectsLabel(dirs, home) {
  const list = asArray(dirs).filter((dir) => typeof dir === 'string' && dir.length > 0);
  if (list.length === 0) return { value: 'none found', title: undefined };
  // Shorten to `~/…` only when the boot profile's real home says the directory
  // actually is under it (or is it). Without a home, the absolute path is
  // shown as-is: a guessed `~` would fabricate a location.
  const bare =
    typeof home === 'string' && home.length > 0 ? home.replace(/\/+$/, '') : null;
  const short = list.map((dir) => {
    if (bare !== null && (dir === bare || dir.startsWith(`${bare}/`))) {
      const rest = dir.slice(bare.length).replace(/^\//, '');
      return rest.length === 0 ? '~' : `~/${rest}`;
    }
    return dir;
  });
  return { value: short.join(', '), title: list.join(', ') };
}

/**
 * The right-column machine facts, from the boot PC profile only. A count the
 * profile did not carry is `unavailable`, never `0`.
 * @param {object|null|undefined} machine
 * @returns {Array<{k: string, v: string, title?: string}>|null}
 */
export function machineFacts(machine) {
  if (machine === null || machine === undefined || typeof machine !== 'object') return null;
  const projects = projectsLabel(machine.common_dirs, machine.home);
  const session =
    typeof machine.session === 'string' && machine.session.length > 0 ? machine.session : 'unknown';
  const facts = [
    { k: 'Session', v: session },
    {
      k: 'Apps',
      v: Number.isInteger(machine.apps) ? `${groupThousands(machine.apps)} .desktop` : 'unavailable',
    },
    {
      k: 'PATH binaries',
      v: Number.isInteger(machine.path_binaries)
        ? groupThousands(machine.path_binaries)
        : 'unavailable',
    },
    { k: 'Projects', v: projects.value },
  ];
  if (projects.title !== undefined) facts[3].title = projects.title;
  return facts;
}

/** An honest unavailable state for a missing bridge or a rejected query. */
export function unavailableState(reason) {
  return {
    ok: false,
    reason,
    total: null,
    episodes: [],
    store: null,
    machine: null,
    skipped: 0,
  };
}

/**
 * Normalise one backend `memory` frame into the state the page renders.
 *
 * `{memory: {...}}` (the relayed frame) and the inner `{...}` are both
 * accepted. A readable-but-empty store is `ok` with zero rows; an unreadable
 * store, a frame with no store facts, or a readable store none of whose rows
 * could be read is `ok: false` with a reason — the page can never show "no
 * episodes yet" for a log it cannot read.
 * @param {unknown} frame
 * @returns {{ok: boolean, reason: string|null, total: number|null, episodes: Array<object>, store: object|null, machine: object|null, skipped: number}}
 */
export function memorySummary(frame) {
  if (frame === null || frame === undefined || typeof frame !== 'object') {
    return unavailableState('no memory frame received from the Agent Backend');
  }
  const memory =
    frame.memory !== null && typeof frame.memory === 'object' ? frame.memory : frame;
  const store = memory.store;
  if (store === null || store === undefined || typeof store !== 'object') {
    return {
      ...unavailableState('the memory frame carried no store facts'),
      machine: memory.machine ?? null,
    };
  }
  const machine = memory.machine ?? null;
  const episodes = asArray(memory.episodes);
  const skipped = Number.isInteger(memory.skipped) ? memory.skipped : 0;
  if (store.readable !== true) {
    const reason =
      typeof store.reason === 'string' && store.reason.length > 0
        ? store.reason
        : 'episode store unreadable';
    return { ok: false, reason, total: null, episodes: [], store, machine, skipped };
  }
  const total = Number.isInteger(memory.total) ? memory.total : episodes.length;
  if (total > 0 && episodes.length === 0) {
    // The store is readable and says it holds episodes, yet no row could be
    // read: label the page, never show the empty-log copy.
    return {
      ok: false,
      reason: `the episode store reports ${total} episode(s), but none could be read`,
      total,
      episodes: [],
      store,
      machine,
      skipped,
    };
  }
  return { ok: true, reason: null, total, episodes, store, machine, skipped };
}
