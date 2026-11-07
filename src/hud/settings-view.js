/**
 * Thera HUD — Settings page view model.
 *
 * Pure, dependency-free logic over two backend frames:
 *
 * * `settings` (`settings_frame` in `backend/thera/composition.py`) — typed
 *   values, the boot snapshot, the store's honest load status, the last write
 *   attempt, and the real paths this app owns.
 * * `keys` (`keys_frame`) — the ticket-27 BYOK surface: per-leg source, mask
 *   and last probe, plus the two real counts (legs up vs keys stored).
 *
 * The honesty rule again: a stored key is not a working key. Only a probe
 * result in *this* process turns a row green; a missing key is `absent` with
 * the consequence named; a boot-only switch that differs from what this
 * process booted with says `applies next launch`; a value nothing consumes
 * says `stored · not wired`. Unknown/missing fields are `null`, never
 * invented defaults presented as fact.
 *
 * Kept separate from the DOM so `node --test` imports it directly (see
 * ../test/settings-view.test.mjs).
 */

/** The three provider legs, in the order the page shows them. */
export const KEY_LEGS = ['stt', 'classifier', 'planner'];

/** Switches read once at boot: a change waits for the next launch. */
export const BOOT_ONLY_FIELDS = ['voice_capture', 'prewarm_cdp', 'native_x11'];

/** Fields that persist but have no consumer in this build. */
export const STORED_ONLY_FIELDS = [
  'input_modes',
  'voice_verbosity',
  'vision_toggle',
  'vision_needed_popup_toggle',
];

/** The seven-field schema, mirroring `SettingsValues` defaults. */
export const SETTINGS_DEFAULTS = {
  vision_toggle: false,
  input_modes: 'hold-to-talk',
  vision_needed_popup_toggle: true,
  voice_verbosity: 'smart-on-error',
  prewarm_cdp: false,
  native_x11: false,
  voice_capture: false,
};

/** The four files the Data section names; one real path each. */
export const DATA_PATHS = ['keys', 'settings', 'profile', 'episodes'];

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value);
}

function asCount(value) {
  return Number.isInteger(value) && value >= 0 ? value : null;
}

/** `HH:MM` in the viewer's local time, or null when no real timestamp. */
export function clockTime(seconds) {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return null;
  const date = new Date(seconds * 1000);
  if (Number.isNaN(date.getTime())) return null;
  return `${String(date.getHours()).padStart(2, '0')}:${String(
    date.getMinutes(),
  ).padStart(2, '0')}`;
}

/** A real path, shortened to `~/…` only when the frame's home proves it. */
export function shortPath(path, home) {
  if (typeof path !== 'string' || path.length === 0) return '';
  if (typeof home !== 'string' || home.length === 0) return path;
  const bare = home.replace(/\/+$/, '');
  if (bare.length === 0) return path;
  if (path === bare) return '~';
  return path.startsWith(`${bare}/`) ? `~/${path.slice(bare.length + 1)}` : path;
}

/** An honest unavailable keys state: no invented legs, no green. */
export function keysUnavailable(reason) {
  return {
    ok: false,
    reason,
    path: null,
    store: null,
    stored: null,
    legs: [],
    legsUp: 0,
    lastChange: null,
    head: { label: 'keys unavailable', tone: 'attention' },
  };
}

function probeView(probe) {
  if (!isObject(probe)) return null;
  const status =
    probe.status === 'ok' || probe.status === 'rejected' || probe.status === 'unreachable'
      ? probe.status
      : 'unknown';
  return {
    status,
    at: typeof probe.at === 'number' && Number.isFinite(probe.at) ? probe.at : null,
    detail:
      typeof probe.detail === 'string' && probe.detail.length > 0 ? probe.detail : null,
    time: clockTime(probe.at),
  };
}

function legState(present, probe, leg) {
  if (!present) return 'absent';
  if (probe === null) return 'untested';
  if (probe.status === 'ok') return leg === 'classifier' ? 'fallback' : 'live';
  return probe.status;
}

function legTag(state) {
  switch (state) {
    case 'live':
      return 'live';
    case 'fallback':
      return 'fallback';
    case 'rejected':
      return 'rejected';
    case 'unreachable':
      return 'unreachable';
    case 'absent':
      return 'absent';
    case 'unknown':
      return 'unknown result';
    default:
      return 'not tested';
  }
}

function legTone(state) {
  if (state === 'live') return 'ok';
  if (state === 'fallback' || state === 'rejected' || state === 'unreachable') {
    return 'warn';
  }
  return 'stop';
}

function legDetail(state, leg, probe) {
  switch (state) {
    case 'absent':
      return 'No key resolves for this leg. Turns that need it end stopped with the missing key named.';
    case 'untested':
      return 'The key is stored but has not been probed in this session; no green until it is.';
    case 'rejected':
      return probe?.detail ?? 'The provider rejected the key without a detail line.';
    case 'unreachable':
      return probe?.detail ?? 'The provider could not be reached.';
    case 'unknown':
      return 'The provider returned a probe result this page does not recognise; no green is claimed.';
    case 'live':
      return null;
    default:
      return leg === 'classifier'
        ? 'The fallback works, but this is not the preferred classifier leg; confidence is uncalibrated.'
        : null;
  }
}

/**
 * One provider row from the keys frame.
 *
 * `testing` is a page-local transient (a probe is in flight); it is never
 * derived from a frame, because the backend only ever reports a real result.
 * @param {object} leg the backend leg object
 * @param {{testing?: boolean}} [local]
 */
export function keyRow(leg, local = {}) {
  const id = typeof leg?.leg === 'string' ? leg.leg : '';
  const present = leg?.present === true;
  const probe = probeView(leg?.last_probe);
  const state = legState(present, probe, id);
  const testing = present && local.testing === true;
  const tag = testing ? 'testing…' : legTag(state);
  const source = typeof leg?.source === 'string' ? leg.source : 'absent';
  const stored = leg?.stored === true;
  const masked = present && typeof leg?.masked === 'string' && leg.masked.length > 0
    ? leg.masked
    : present
      ? 'masked key unavailable'
      : 'no key';
  const sourceText =
    source === 'environment'
      ? stored
        ? 'environment · overrides stored key'
        : 'environment'
      : source === 'key file'
        ? 'key file'
        : 'not connected';
  const probeText = testing
    ? 'testing…'
    : state === 'absent'
      ? ''
      : probe === null
        ? 'not tested'
        : probe.status === 'ok'
          ? probe.time === null
            ? 'probed'
            : `probed ${probe.time}`
          : probe.time === null
            ? probe.status
            : `${probe.status} ${probe.time}`;

  return {
    leg: id,
    provider: typeof leg?.provider === 'string' ? leg.provider : id,
    env: typeof leg?.env === 'string' ? leg.env : '',
    present,
    stored,
    source,
    sourceText,
    shadowed: source === 'environment' && stored,
    masked,
    probe,
    probeText,
    state,
    tag,
    tone: testing ? 'warn' : legTone(state),
    detail: testing ? 'Probing the provider with the resolved key…' : legDetail(state, id, probe),
    actions: present ? ['test', 'replace', 'remove'] : ['connect'],
    up: present && (probe === null || probe.status === 'ok'),
  };
}

/** `1 leg up` / `2 legs up` / `no legs up`. */
export function legsUpLabel(count) {
  if (count === 0) return 'no legs up';
  return `${count} leg${count === 1 ? '' : 's'} up`;
}

/**
 * Normalise a `keys` frame (wrapper or inner) into the page state.
 * A frame with no legs is unavailable, never "all absent": absence is a
 * per-leg fact the backend has to report.
 * @param {unknown} frame
 */
export function keysSummary(frame) {
  if (!isObject(frame)) return keysUnavailable('no keys frame received from the Agent Backend');
  const keys = isObject(frame.keys) ? frame.keys : frame;
  const rawLegs = Array.isArray(keys.legs) ? keys.legs : null;
  if (rawLegs === null) return keysUnavailable('the keys frame carried no legs');
  const byId = new Map();
  for (const raw of rawLegs) {
    if (isObject(raw) && typeof raw.leg === 'string') byId.set(raw.leg, raw);
  }
  // A leg the backend did not report is unavailable, not absent: it cannot be
  // rendered as a missing key (that would invent a state).
  const missing = KEY_LEGS.filter((id) => !byId.has(id));
  if (missing.length > 0) {
    return keysUnavailable(`the keys frame is missing leg(s): ${missing.join(', ')}`);
  }
  const legs = KEY_LEGS.map((id) => keyRow(byId.get(id)));
  const legsUp = legs.filter((leg) => leg.up).length;
  const store = isObject(keys.store) ? keys.store : null;
  const lastChange = isObject(keys.last_change)
    ? {
        leg: typeof keys.last_change.leg === 'string' ? keys.last_change.leg : null,
        action:
          keys.last_change.action === 'set' || keys.last_change.action === 'remove'
            ? keys.last_change.action
            : null,
        changed: keys.last_change.changed === true,
        reason:
          typeof keys.last_change.reason === 'string' &&
          keys.last_change.reason.length > 0
            ? keys.last_change.reason
            : null,
      }
    : null;
  return {
    ok: true,
    reason: null,
    path: typeof keys.path === 'string' ? keys.path : null,
    store,
    stored: asCount(keys.stored),
    legs,
    legsUp,
    lastChange,
    head: {
      label: legsUpLabel(legsUp),
      tone: legsUp === KEY_LEGS.length ? 'live' : 'attention',
    },
  };
}

/** An honest unavailable settings state. */
export function settingsUnavailable(reason) {
  return {
    ok: false,
    reason,
    path: null,
    home: null,
    values: null,
    bootValues: null,
    store: null,
    lastSave: null,
    paths: null,
  };
}

/**
 * Normalise a `settings` frame (wrapper or inner) into the page state.
 * A corrupt/unreadable store is `ok: false` with the store reason: the page
 * shows the failure, never a clean-looking defaults claim.
 * @param {unknown} frame
 */
export function settingsSummary(frame) {
  if (!isObject(frame))
    return settingsUnavailable('no settings frame received from the Agent Backend');
  const settings = isObject(frame.settings) ? frame.settings : frame;
  const store = isObject(settings.store) ? settings.store : null;
  if (store === null) {
    return settingsUnavailable('the settings frame carried no store facts');
  }
  const values = isObject(settings.values) ? settings.values : null;
  const bootValues = isObject(settings.boot_values) ? settings.boot_values : null;
  const paths = isObject(settings.paths) ? settings.paths : null;
  const lastSave = isObject(settings.last_save)
    ? {
        field:
          typeof settings.last_save.field === 'string' ? settings.last_save.field : null,
        saved: settings.last_save.saved === true,
        at:
          typeof settings.last_save.at === 'number' && Number.isFinite(settings.last_save.at)
            ? settings.last_save.at
            : null,
        reason:
          typeof settings.last_save.reason === 'string' &&
          settings.last_save.reason.length > 0
            ? settings.last_save.reason
            : null,
      }
    : null;
  const status = typeof store.status === 'string' ? store.status : 'unknown';
  const unhealthy = status !== 'ok' && status !== 'missing';
  return {
    ok: !unhealthy,
    reason: unhealthy
      ? typeof store.reason === 'string' && store.reason.length > 0
        ? store.reason
        : `settings store is ${status}`
      : null,
    path: typeof settings.path === 'string' ? settings.path : null,
    home: typeof settings.home === 'string' ? settings.home : null,
    values,
    bootValues,
    store: {
      status,
      reason: typeof store.reason === 'string' ? store.reason : null,
      warnings: Array.isArray(store.warnings)
        ? store.warnings.filter((warning) => typeof warning === 'string')
        : [],
    },
    lastSave,
    paths,
  };
}

/**
 * One switch row. `pendingRestart` is true only for a boot-only field whose
 * stored value differs from the snapshot this process booted with; a
 * stored-only field always says so. Missing values are `null` (the switch is
 * disabled), never the default presented as the file's value.
 * @param {{ok: boolean, values: object|null, bootValues: object|null}} summary
 * @param {string} field
 */
export function settingRow(summary, field) {
  const values = isObject(summary?.values) ? summary.values : null;
  const bootValues = isObject(summary?.bootValues) ? summary.bootValues : null;
  const value =
    values !== null && Object.prototype.hasOwnProperty.call(values, field)
      ? values[field]
      : null;
  const boot =
    bootValues !== null && Object.prototype.hasOwnProperty.call(bootValues, field)
      ? bootValues[field]
      : null;
  const bootOnly = BOOT_ONLY_FIELDS.includes(field);
  const storedOnly = STORED_ONLY_FIELDS.includes(field);
  const saveFailed =
    summary?.lastSave !== null &&
    summary?.lastSave !== undefined &&
    summary.lastSave.field === field &&
    summary.lastSave.saved === false;
  const pendingRestart =
    summary?.ok === true &&
    bootOnly &&
    !saveFailed &&
    value !== null &&
    boot !== null &&
    value !== boot;
  let tag = null;
  if (saveFailed) tag = { text: 'not saved', tone: 'warn' };
  else if (pendingRestart) tag = { text: 'applies next launch', tone: 'warn' };
  else if (storedOnly) tag = { text: 'stored · not wired', tone: 'stop' };
  return {
    field,
    value,
    boot,
    kind: bootOnly ? 'boot' : storedOnly ? 'stored' : 'unknown',
    pendingRestart,
    saveFailed,
    tag,
    disabled: summary?.ok !== true || value === null,
  };
}

/** The honest line under the page when a write was attempted this process. */
export function saveNote(summary) {
  const last = summary?.lastSave;
  if (!last) return null;
  if (last.saved) {
    const time = clockTime(last.at);
    return {
      tone: 'ok',
      text: time === null ? 'Saved' : `Saved ${time}`,
    };
  }
  return {
    tone: 'warn',
    text: `Not saved — ${last.reason ?? 'the backend gave no reason'}`,
  };
}

/** One Data row; an absent path is labelled, never rendered as a guess. */
export function dataRow(summary, key) {
  const paths = isObject(summary?.paths) ? summary.paths : null;
  const raw = paths !== null && typeof paths[key] === 'string' ? paths[key] : null;
  return {
    key,
    absolute: raw,
    display: raw === null ? 'path unavailable' : shortPath(raw, summary?.home ?? null),
    copyable: raw !== null && raw.length > 0,
  };
}

/** The keys count in the Data block, distinct from legs up. */
export function storedLabel(summary) {
  const stored = asCount(summary?.stored);
  if (stored === null) return 'stored count unavailable';
  return `${stored} stored`;
}

/**
 * The keys file's real mode line for the Data block. The mode comes from the
 * frame, never from the 0600 policy: a loose or missing file is labelled as
 * what it is.
 */
export function keysModeLabel(summary) {
  if (summary === null || summary === undefined) return 'mode …';
  if (summary.ok === false) return 'mode unknown';
  const mode = summary.store?.mode;
  if (typeof mode === 'string' && /^0[0-7]{3}$/.test(mode)) return `mode ${mode}`;
  if (summary.store?.status === 'missing') return 'not created yet';
  return 'mode unknown';
}

/** The store warning lines, verbatim; empty when the load was clean. */
export function storeWarnings(summary) {
  return Array.isArray(summary?.store?.warnings)
    ? summary.store.warnings.filter((warning) => typeof warning === 'string')
    : [];
}

/** True only when the settings file itself could not be trusted. */
export function corruptSettings(summary) {
  return summary?.store?.status === 'corrupt' || summary?.store?.status === 'unreadable';
}

/** The last key set/remove, as one honest notice; null before any attempt. */
export function keysChangeNote(summary) {
  const change = summary?.lastChange;
  if (!change) return null;
  const provider =
    summary.legs.find((leg) => leg.leg === change.leg)?.provider ?? change.leg ?? 'this leg';
  if (change.changed) {
    return {
      tone: 'ok',
      text:
        change.action === 'remove'
          ? `Removed the stored ${provider} key.`
          : `Stored the ${provider} key.`,
    };
  }
  return {
    tone: 'warn',
    text: `No change — ${change.reason ?? 'the store gave no reason'}`,
  };
}

/** The seven values in schema order, for a compact read-out. */
export function settingsFields(summary) {
  const values = isObject(summary?.values) ? summary.values : {};
  return Object.keys(SETTINGS_DEFAULTS).map((field) => ({
    field,
    value: Object.prototype.hasOwnProperty.call(values, field) ? values[field] : null,
  }));
}
