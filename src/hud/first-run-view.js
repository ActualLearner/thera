/**
 * Thera HUD — First-run page view model (ticket 28).
 *
 * Pure, dependency-free logic over the same two backend frames the Settings
 * page consumes (`settings`, `keys`) plus the Desktop Shell's first-run
 * marker answers. The heavy lifting is inherited from `settings-view.js` —
 * the boot-only rules (`applies next launch` / `not saved`), the short-path
 * proof rule, and the leg states — so the two pages can never disagree about
 * what a state means. Only the first-run-specific assembly lives here:
 *
 *   - the three reversible choices and their honest one-liners;
 *   - the first-run marker note for a re-opened page;
 *   - the primary action's save outcome (`Not saved — …` stays put).
 *
 * Kept separate from the DOM so `node --test` imports it directly.
 */

import { dataRow, saveNote, settingRow } from './settings-view.js';

/** Every provider action routes to the Settings page's key rows. */
export const PROVIDERS_HREF = 'settings.html#providers';
export const SETTINGS_HREF = 'settings.html';
export const CONSOLE_HREF = 'index.html';

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

// --------------------------------------------------------------------------
// Voice (the real `voice_capture` switch, same rules as Settings)
// --------------------------------------------------------------------------

/**
 * The voice switch's state. Delegates to `settingRow` so the boot-only tags
 * (`applies next launch`, and `not saved` for a refused write) are the SAME
 * rules Settings uses. An unavailable frame keeps the switch disabled and
 * `voiceNote` names the reason — never the default presented as the value.
 * @param {object} summary a `settingsSummary` state
 */
export function voiceState(summary) {
  const row = settingRow(summary, 'voice_capture');
  return {
    field: row.field,
    value: row.value,
    boot: row.boot,
    disabled: row.disabled,
    pendingRestart: row.pendingRestart,
    saveFailed: row.saveFailed,
    tag: row.tag,
  };
}

/**
 * `null` when nothing needs saying; otherwise the labelled line under the
 * voice card — the unavailable reason first, the last write attempt (via
 * `saveNote`) otherwise.
 */
export function voiceNote(summary) {
  if (summary?.ok === false) {
    const reason =
      typeof summary.reason === 'string' && summary.reason.length > 0
        ? summary.reason
        : 'Settings are unavailable';
    return { tone: 'warn', text: reason };
  }
  return saveNote(summary);
}

// --------------------------------------------------------------------------
// Memory (the real episodes path, shortened only when `home` proves it)
// --------------------------------------------------------------------------

/** The episode-log row. `display`/`copyable` come from `dataRow`, verbatim. */
export function memoryRow(summary) {
  const row = dataRow(summary, 'episodes');
  return { key: row.key, display: row.display, absolute: row.absolute, copyable: row.copyable };
}

// --------------------------------------------------------------------------
// Providers (three legs, real state, no dead controls)
// --------------------------------------------------------------------------

/**
 * One provider row for the first-run page from a `keysSummary().legs` entry
 * (a `settings-view.keyRow` output, which already carries the real leg
 * state, tone, env and consequence detail). Absent legs offer `Connect`;
 * present legs say `Manage in Settings` — the same real link, never a dead
 * control — because the BYOK store, replace/remove and probes all live on
 * Settings. A leg the frame did not carry stays labelled unavailable; it is
 * never rendered as a missing key.
 * @param {object|null} leg one `keysSummary().legs` entry
 */
export function providerRow(leg) {
  if (isObject(leg)) {
    return {
      leg: leg.leg,
      provider: leg.provider,
      env: leg.env,
      state: leg.state,
      tag: leg.tag,
      tone: leg.tone,
      detail: leg.detail,
      present: leg.present === true,
      connect: Array.isArray(leg.actions) && leg.actions.includes('connect'),
      manage: leg.present === true,
      href: PROVIDERS_HREF,
    };
  }
  return {
    leg: null,
    provider: null,
    env: '',
    state: 'unavailable',
    tag: 'unavailable',
    tone: 'stop',
    detail: 'this leg was not in the keys frame',
    present: false,
    connect: false,
    manage: false,
    href: null,
  };
}

// --------------------------------------------------------------------------
// Marker + primary action
// --------------------------------------------------------------------------

/**
 * The small honest line shown when the page is reopened after setup already
 * completed. `null` means the page shows nothing extra.
 * @param {unknown} status the shell's `{completed, path, reason}` answer
 */
export function markerNote(status) {
  if (isObject(status) && status.completed === true) {
    return {
      tone: 'ok',
      text: 'Setup was completed earlier — this page stays available and every choice below still applies.',
    };
  }
  return null;
}

/**
 * The primary action's outcome. On success the page navigates to the
 * console, so only `saved` matters; on failure the page stays put and shows
 * `Not saved — <reason>` — never a fabricated success, never a missing
 * answer read as one.
 * @param {unknown} result the shell's `{saved, path, reason}` answer
 */
export function saveOutcome(result) {
  if (isObject(result) && result.saved === true) return { saved: true, text: null };
  const reason =
    typeof result?.reason === 'string' && result.reason.length > 0
      ? result.reason
      : 'the shell gave no answer';
  return { saved: false, text: `Not saved — ${reason}` };
}
