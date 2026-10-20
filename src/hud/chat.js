/**
 * Thera HUD — chat / audit record rendering.
 *
 * Pure, dependency-free logic for the chat panel. Records are **records, not
 * prose**: the Agent Backend streams addressable objects (`id`, `timestamp`,
 * `kind` + a kind-specific payload), and this module only validates their wire
 * shape and formats one line. It never applies rules (thresholds, tool
 * allowlists, correction logic) — those belong to the backend.
 *
 * Mirrors `thera/chatlog.py` (source of truth) and the `{"chat": …}` frame the
 * Desktop Shell relays on the `chat-event` channel.
 *
 * Data honesty (A3): a record without the addressing trio is not usable and is
 * rejected; a record with missing payload fields is kept and rendered with an
 * explicit placeholder. Nothing is invented to fill a gap.
 */

/** @typedef {'transcript'|'plan'|'action'|'verdict'|'vision'} ChatRecordKind */

/** The five wire discriminators; order matches `RecordKind` in chatlog.py. */
export const CHAT_KINDS = Object.freeze({
  TRANSCRIPT: 'transcript',
  PLAN: 'plan',
  ACTION: 'action',
  VERDICT: 'verdict',
  VISION: 'vision',
});

/** Maximum records retained in the HUD (the panel shows the tail). */
export const CHAT_LIMIT = 500;

/** @returns {ChatRecord[]} */
export function initialChat() {
  return [];
}

function optionalString(value) {
  return typeof value === 'string' && value.length > 0 ? value : null;
}

function optionalNumber(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function optionalInt(value) {
  return Number.isInteger(value) ? value : null;
}

function optionalBool(value) {
  return typeof value === 'boolean' ? value : null;
}

function optionalArgs(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value
    : null;
}

/** @returns {{tool: string|null, args: object|null}} */
function normalizeStep(raw) {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    return { tool: null, args: null };
  }
  return { tool: optionalString(raw.tool), args: optionalArgs(raw.args) };
}

/**
 * Validate one wire record. Throws when the object cannot be addressed
 * (missing id/timestamp or unknown kind); callers must treat that as a
 * malformed frame, not as a record.
 *
 * @param {unknown} raw
 * @returns {ChatRecord}
 */
export function normalizeRecord(raw) {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new TypeError(`chat record must be an object, got ${typeof raw}`);
  }
  const { id, timestamp, kind } = /** @type {any} */ (raw);
  if (typeof id !== 'string' || id.length === 0) {
    throw new TypeError(`chat record.id must be a non-empty string, got ${JSON.stringify(id)}`);
  }
  if (typeof timestamp !== 'number' || !Number.isFinite(timestamp)) {
    throw new TypeError(
      `chat record.timestamp must be an epoch-seconds number, got ${JSON.stringify(timestamp)}`,
    );
  }
  const base = { id, timestamp, kind };
  switch (kind) {
    case CHAT_KINDS.TRANSCRIPT:
      return { ...base, text: optionalString(raw.text) };
    case CHAT_KINDS.PLAN:
      return {
        ...base,
        rationale: optionalString(raw.rationale),
        confidence: optionalNumber(raw.confidence),
        steps: Array.isArray(raw.steps) ? raw.steps.map(normalizeStep) : null,
      };
    case CHAT_KINDS.ACTION: {
      const step = normalizeStep(raw.step);
      return {
        ...base,
        stepIndex: optionalInt(raw.step_index),
        stepTotal: optionalInt(raw.step_total),
        tool: step.tool,
        args: step.args,
        ok: optionalBool(raw.ok),
        exitCode: optionalInt(raw.exit_code),
        stdout: typeof raw.stdout === 'string' ? raw.stdout : '',
        stderr: typeof raw.stderr === 'string' ? raw.stderr : '',
        reason: optionalString(raw.reason),
      };
    }
    case CHAT_KINDS.VERDICT:
      return {
        ...base,
        succeeded: optionalBool(raw.succeeded),
        detail: optionalString(raw.detail),
      };
    case CHAT_KINDS.VISION:
      return {
        ...base,
        active: optionalBool(raw.active),
        message: optionalString(raw.message),
        reason: optionalString(raw.reason),
        app: optionalString(raw.app),
        popup: optionalBool(raw.popup),
        target: optionalString(raw.target),
      };
    default:
      throw new TypeError(
        `chat record.kind must be one of ${Object.values(CHAT_KINDS).join(', ')}, got ${JSON.stringify(kind)}`,
      );
  }
}

/**
 * Append one record, keeping the newest `CHAT_LIMIT`. Pure.
 * @param {ChatRecord[]} records
 * @param {unknown} raw
 * @returns {ChatRecord[]}
 */
export function appendRecord(records, raw) {
  const record = normalizeRecord(raw);
  const kept =
    records.length >= CHAT_LIMIT
      ? records.slice(records.length - CHAT_LIMIT + 1)
      : records;
  return [...kept, record];
}

/**
 * The record with this id, or null. The seam a future correction surface uses
 * to point at one row.
 * @param {ChatRecord[]} records
 * @param {string} id
 * @returns {ChatRecord|null}
 */
export function chatById(records, id) {
  return records.find((record) => record.id === id) ?? null;
}

/** @param {{stepIndex: number|null, stepTotal: number|null}} record */
function stepLabel(record) {
  if (record.stepIndex === null || record.stepTotal === null) return 'Step';
  return `Step ${record.stepIndex}/${record.stepTotal}`;
}

/**
 * One rendered line: a short label plus an honest text body.
 * @param {ChatRecord} record
 * @returns {{label: string, text: string}}
 */
export function recordLine(record) {
  switch (record.kind) {
    case CHAT_KINDS.TRANSCRIPT:
      return {
        label: 'You',
        text:
          record.text === null
            ? '(transcript text unavailable)'
            : `“${record.text}”`,
      };
    case CHAT_KINDS.PLAN: {
      const parts = [record.rationale ?? '(no rationale recorded)'];
      if (record.steps === null) {
        parts.push('steps unavailable');
      } else {
        parts.push(`${record.steps.length} step${record.steps.length === 1 ? '' : 's'}`);
      }
      parts.push(
        record.confidence === null
          ? 'confidence unavailable'
          : `confidence ${record.confidence.toFixed(2)}`,
      );
      return { label: 'Thera', text: parts.join(' · ') };
    }
    case CHAT_KINDS.ACTION: {
      const parts = [record.tool ?? 'unknown tool'];
      if (record.ok === null) {
        parts.push('outcome unavailable');
      } else if (record.ok) {
        parts.push('ok');
      } else if (record.reason !== null) {
        parts.push(record.reason);
      } else if (record.exitCode !== null) {
        parts.push(`exit ${record.exitCode}`);
      } else {
        parts.push('failed');
      }
      // Only a failure detail is worth the line; successful stdout stays in
      // the record for an inspector/correction surface.
      if (record.ok !== true && record.stderr) parts.push(record.stderr);
      return { label: stepLabel(record), text: parts.join(' · ') };
    }
    case CHAT_KINDS.VERDICT:
      if (record.succeeded === true) {
        return { label: 'Done', text: record.detail ?? 'completed' };
      }
      if (record.succeeded === false) {
        return { label: 'Stopped', text: record.detail ?? 'failed (no detail)' };
      }
      return { label: 'Verdict', text: 'outcome unavailable' };
    case CHAT_KINDS.VISION:
      if (record.active === null) {
        return { label: 'Vision', text: 'state unavailable' };
      }
      return {
        label: 'Vision',
        text:
          record.message ??
          (record.active ? '👁 Vision is active' : record.reason ?? 'vision blocked'),
      };
    default:
      throw new TypeError(`unhandled chat record kind: ${JSON.stringify(record.kind)}`);
  }
}

/**
 * @typedef {object} ChatRecordBase
 * @property {string} id
 * @property {number} timestamp  Epoch seconds (matches Episodes rows).
 * @property {ChatRecordKind} kind
 */

/**
 * @typedef {ChatRecordBase & {text: string|null}} TranscriptChatRecord
 * @typedef {ChatRecordBase & {rationale: string|null, confidence: number|null, steps: Array<{tool: string|null, args: object|null}>|null}} PlanChatRecord
 * @typedef {ChatRecordBase & {
 *   stepIndex: number|null, stepTotal: number|null,
 *   tool: string|null, args: object|null,
 *   ok: boolean|null, exitCode: number|null,
 *   stdout: string, stderr: string, reason: string|null,
 * }} ActionChatRecord
 * @typedef {ChatRecordBase & {succeeded: boolean|null, detail: string|null}} VerdictChatRecord
 * @typedef {ChatRecordBase & {
 *   active: boolean|null, message: string|null, reason: string|null,
 *   app: string|null, popup: boolean|null, target: string|null,
 * }} VisionChatRecord
 * @typedef {TranscriptChatRecord | PlanChatRecord | ActionChatRecord | VerdictChatRecord | VisionChatRecord} ChatRecord
 */
