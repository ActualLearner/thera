/**
 * Thera HUD — Settings page wiring.
 *
 * Two backend frames, both relayed by the Rust shell:
 *
 * * `settings` (`settings-event`, asked for with `settings_status`) — typed
 *   values, the boot snapshot, the store's honest load status, the last
 *   write attempt, and the real file paths.
 * * `keys` (`keys-event`, asked for with `keys_status`) — the ticket-27 BYOK
 *   surface: per-leg source, mask, last probe, and the two real counts.
 *
 * All decisions about what a state means live in `settings-view.js` (tested
 * in ../test/settings-view.test.mjs). This file only renders them and sends
 * the commands. A missing bridge or a rejected command is labelled; a stored
 * key is never painted green before a real probe says so.
 */

import {
  KEY_LEGS,
  corruptSettings,
  dataRow,
  keysChangeNote,
  keysModeLabel,
  keysSummary,
  keysUnavailable,
  saveNote,
  settingRow,
  settingsSummary,
  settingsUnavailable,
  shortPath,
  storedLabel,
  storeWarnings,
} from './settings-view.js';
import { demoKeysFrame, demoSettingsFrame } from './settings-demo.js';

/** The Tauri channels carrying `{"settings": {...}}` / `{"keys": {...}}`. */
export const SETTINGS_EVENT_NAME = 'settings-event';
export const KEYS_EVENT_NAME = 'keys-event';

let keysFrame = null;
let settingsFrame = null;
let keysState = null;
let settingsState = null;
/** A failed keys command, shown until the next real frame replaces it. */
let keysError = null;
/** A failed settings command/write timeout; the frame does not describe it. */
let settingsError = null;
/** True only when `?demo=1` is honoured because no live shell bridge exists. */
let demoActive = false;
/** Per-field safety timers for writes the backend never confirms. */
const writeTimers = new Map();
/** Per-leg safety timers for probes/saves whose frame never arrives. */
const probeTimers = new Map();

/** A probe is in flight for this leg; page-local, never a frame claim. */
const testingLegs = new Set();
/** A key was just saved; probe once its frame confirms the key is present. */
const probeAfterSave = new Set();
/** A settings write is in flight; holds the switches still until it answers. */
const savingFields = new Set();

let dialogLeg = null;
let dialogMode = 'connect';
let removeLeg = null;
let visionPending = false;

let themeWired = false;
let togglesWired = false;
let dialogsWired = false;
let copyWired = false;
let tocWired = false;

let keysTimer = null;
let settingsTimer = null;

function qsa(selector) {
  if (typeof document.querySelectorAll !== 'function') return [];
  return Array.from(document.querySelectorAll(selector));
}

function qs(selector) {
  if (typeof document.querySelector === 'function') return document.querySelector(selector);
  return null;
}

function dom() {
  return {
    status: document.getElementById('keys-status'),
    legsCount: qs('[data-legs-count]'),
    keysNote: document.getElementById('keys-note'),
    keysChange: document.getElementById('keys-change'),
    keysFootPath: qs('[data-keys-foot-path]'),
    keysDialogPaths: qsa('[data-keys-dialog-path]'),
    keysStored: qs('[data-keys-stored]'),
    keysMode: qs('[data-keys-mode]'),
    keysRows: qsa('[data-key-leg]'),
    railLinks: qsa('[data-rail-leg]'),
    settingsNotice: document.getElementById('settings-notice'),
    settingsNote: document.getElementById('settings-note'),
    settingRows: qsa('[data-setting-row]'),
    settingValues: qsa('[data-setting-value]'),
    toggles: qsa('[data-setting-toggle]'),
    dataPaths: qsa('[data-data-path]'),
    copyButtons: qsa('[data-copy-path]'),
    corruptNote: document.getElementById('settings-corrupt-note'),
    settingsReason: qs('[data-settings-reason]'),
    settingsWarnings: document.getElementById('settings-warnings'),
    visionDialog: /** @type {HTMLDialogElement|null} */ (document.getElementById('vision-dialog')),
    visionToggle: /** @type {HTMLInputElement|null} */ (document.getElementById('vision-toggle')),
    visionPreview: document.getElementById('vision-preview'),
    visionConfirm: document.getElementById('vision-confirm'),
    keyDialog: /** @type {HTMLDialogElement|null} */ (document.getElementById('key-dialog')),
    keyTitle: qs('[data-key-title]'),
    keySub: qs('[data-key-sub]'),
    keyInput: /** @type {HTMLInputElement|null} */ (document.getElementById('key-input')),
    keySave: /** @type {HTMLButtonElement|null} */ (document.getElementById('key-save')),
    removeDialog: /** @type {HTMLDialogElement|null} */ (
      document.getElementById('key-remove-dialog')
    ),
    removeSub: qs('[data-key-remove-sub]'),
    removeConfirm: document.getElementById('key-remove-confirm'),
    themeToggle: document.getElementById('theme-toggle'),
    themeLabel: document.getElementById('theme-label'),
    main: document.getElementById('main'),
  };
}

function show(node, visible) {
  if (node) node.hidden = !visible;
}

function setNotice(node, tone, text) {
  if (!node) return;
  if (text === null || text === undefined) {
    node.hidden = true;
    node.textContent = '';
    return;
  }
  node.hidden = false;
  node.textContent = text;
  node.className = `settings-notice ${tone}`;
}

function setSectionNote(node, tone, text) {
  if (!node) return;
  if (text === null || text === undefined) {
    node.hidden = true;
    node.textContent = '';
    return;
  }
  node.hidden = false;
  node.textContent = text;
  node.className = `section-note ${tone}`;
}

function railName(provider) {
  return typeof provider === 'string' ? provider.replace(/\s+Token Factory$/, '') : 'Provider';
}

// --------------------------------------------------------------------------
// Rendering
// --------------------------------------------------------------------------

function renderKeys() {
  const el = dom();
  const summary = keysState;
  if (summary === null) {
    if (el.legsCount) el.legsCount.textContent = 'reading keys…';
    if (el.status) el.status.className = 'status';
    renderRail(null);
    setSectionNote(el.keysNote, 'warn', null);
    setSectionNote(el.keysChange, 'ok', null);
    return;
  }

  if (el.legsCount) el.legsCount.textContent = summary.ok ? summary.head.label : 'keys unavailable';
  if (el.status) {
    el.status.className = summary.ok ? `status ${summary.head.tone}` : 'status attention';
  }

  setSectionNote(el.keysNote, 'warn', keysError ?? (summary.ok ? null : summary.reason));
  const change = summary.ok ? keysChangeNote(summary) : null;
  setSectionNote(el.keysChange, change?.tone ?? 'ok', change?.text ?? null);

  for (const rowEl of el.keysRows) {
    const id = rowEl.getAttribute('data-key-leg');
    const row = summary.ok ? summary.legs.find((leg) => leg.leg === id) : null;
    renderKeyRow(rowEl, row, summary);
  }

  renderRail(summary);

  renderKeysPaths();
  if (el.keysStored) el.keysStored.textContent = storedLabel(summary);
  if (el.keysMode) el.keysMode.textContent = keysModeLabel(summary);
}

/**
 * The footnote/dialog paths follow the mockup's `~/…` form only when the
 * settings frame's `home` proves the prefix. Before that frame lands the
 * absolute path is shown: it is real, just longer.
 */
function renderKeysPaths() {
  const el = dom();
  const path = keysState?.path ?? null;
  const short = path === null ? null : shortPath(path, settingsState?.home ?? null);
  for (const node of el.keysFootPath ? [el.keysFootPath] : []) {
    node.textContent = short ?? 'path unavailable';
  }
  for (const node of el.keysDialogPaths) node.textContent = short ?? 'the keys file';
}

function renderKeyRow(rowEl, row, summary) {
  const tag = rowEl.querySelector('[data-key-tag]');
  const mask = rowEl.querySelector('[data-key-mask]');
  const source = rowEl.querySelector('[data-key-source]');
  const dot = rowEl.querySelector('[data-key-dot]');
  const probe = rowEl.querySelector('[data-key-probe]');
  const detail = rowEl.querySelector('[data-key-detail]');
  const env = rowEl.querySelector('[data-key-env]');
  const actions = Array.from(rowEl.querySelectorAll('[data-key-action]'));

  if (row === null) {
    if (tag) {
      tag.textContent = 'unavailable';
      tag.className = 'tag stop';
    }
    if (mask) {
      mask.textContent = '—';
      mask.className = 'key-mask is-absent';
    }
    if (source) source.textContent = 'reading…';
    if (dot) dot.className = 'dot';
    if (probe) probe.textContent = '';
    if (detail) {
      detail.hidden = false;
      detail.textContent = summary.ok ? 'this leg was not in the frame' : summary.reason;
      detail.className = 'key-detail warn';
    }
    for (const button of actions) button.disabled = true;
    return;
  }

  if (env) env.textContent = row.env;
  // The transient probe state sits on top of the last real frame: a row is
  // "testing…" only while this page has a request in flight, never because a
  // frame said so.
  const testing = testingLegs.has(row.leg);
  if (tag) {
    tag.textContent = testing ? 'testing…' : row.tag;
    tag.className = `tag ${testing ? 'warn' : row.tone}`;
  }
  if (mask) {
    mask.textContent = row.masked;
    mask.className = row.present ? 'key-mask' : 'key-mask is-absent';
  }
  if (source) source.textContent = row.sourceText;
  if (dot) {
    dot.className = `dot ${
      testing ? 'warn' : row.tone === 'ok' ? 'ok' : row.tone === 'warn' ? 'warn' : ''
    }`;
  }
  if (probe) probe.textContent = testing ? 'testing…' : row.probeText;
  if (detail) {
    const detailText = testing
      ? 'Probing the provider with the resolved key…'
      : row.detail ?? '';
    detail.hidden = !testing && row.detail === null;
    detail.textContent = detailText;
    detail.className = `key-detail ${testing ? 'warn' : row.tone}`;
  }
  for (const button of actions) {
    const action = button.getAttribute('data-key-action');
    const available = row.actions.includes(action);
    button.hidden = !available;
    button.disabled = !available || !summary.ok || testing;
  }
}

function renderRail(summary) {
  const el = dom();
  for (const link of el.railLinks) {
    const id = link.getAttribute('data-rail-leg');
    const dot = link.querySelector('[data-rail-dot]');
    const name = link.querySelector('[data-rail-name]');
    const state = link.querySelector('[data-rail-state]');
    const row = summary?.ok ? summary.legs.find((leg) => leg.leg === id) : null;
    if (row === null) {
      if (dot) dot.className = 'dot';
      if (state) state.textContent = summary === null ? 'reading…' : 'unavailable';
      continue;
    }
    if (name) name.textContent = railName(row.provider);
    if (dot) dot.className = `dot ${row.tone === 'ok' ? 'live' : row.tone === 'warn' ? 'warn' : ''}`;
    if (state) state.textContent = row.tag;
  }
}

function renderSettings() {
  const el = dom();
  const summary = settingsState;

  if (summary === null) {
    setNotice(el.settingsNotice, 'ok', null);
    setSectionNote(el.settingsNote, 'warn', null);
    for (const toggle of el.toggles) toggle.disabled = true;
    for (const node of el.settingValues) node.textContent = 'reading…';
    for (const node of el.dataPaths) node.textContent = 'reading…';
    for (const button of el.copyButtons) button.disabled = true;
    show(el.corruptNote, false);
    show(el.settingsWarnings, false);
    return;
  }

  const note = saveNote(summary);
  if (settingsError !== null) {
    setNotice(el.settingsNotice, 'warn', settingsError);
  } else {
    setNotice(el.settingsNotice, note?.tone ?? 'ok', note?.text ?? null);
  }
  // A file the backend could not read/answer is named here. The corrupt-file
  // block below carries its own fuller explanation, so this does not repeat it.
  setSectionNote(
    el.settingsNote,
    'warn',
    summary.ok || corruptSettings(summary) ? null : summary.reason,
  );

  for (const toggle of el.toggles) {
    const field = toggle.getAttribute('data-setting-toggle');
    const row = settingRow(summary, field);
    toggle.disabled = row.disabled || savingFields.has(field);
    toggle.checked = row.value === true;
  }

  // Every row's tag comes from one place, whether the row is a switch or a
  // read-only stored value: boot-only differences and "stored · not wired"
  // are facts about the value, not about the control type.
  for (const rowEl of el.settingRows) {
    const field = rowEl.getAttribute('data-setting-row');
    const row = settingRow(summary, field);
    const tag = rowEl.querySelector('[data-setting-tag]');
    if (tag) {
      tag.hidden = row.tag === null;
      tag.textContent = row.tag?.text ?? '';
      tag.className = `tag ${row.tag?.tone ?? 'stop'}`;
    }
  }

  for (const node of el.settingValues) {
    const field = node.getAttribute('data-setting-value');
    const row = settingRow(summary, field);
    node.textContent = row.value === null ? 'unavailable' : String(row.value);
  }

  for (const node of el.dataPaths) {
    const key = node.getAttribute('data-data-path');
    node.textContent = dataRow(summary, key).display;
  }
  for (const button of el.copyButtons) {
    const key = button.getAttribute('data-copy-path');
    button.disabled = !dataRow(summary, key).copyable;
  }

  if (el.corruptNote) {
    el.corruptNote.hidden = !corruptSettings(summary);
    if (el.settingsReason) el.settingsReason.textContent = summary.reason ?? '';
  }
  const warnings = storeWarnings(summary);
  if (el.settingsWarnings) {
    el.settingsWarnings.hidden = warnings.length === 0;
    el.settingsWarnings.textContent = warnings.join(' · ');
  }

  // `home` may have arrived after the keys frame; refresh the footnote so a
  // provable `~/…` is used in place of the absolute path.
  renderKeysPaths();
}

function renderAll() {
  renderKeys();
  renderSettings();
}

// --------------------------------------------------------------------------
// Ingest
// --------------------------------------------------------------------------

function clearTimer(name) {
  if (name === 'keys' && keysTimer !== null) {
    clearTimeout(keysTimer);
    keysTimer = null;
  }
  if (name === 'settings' && settingsTimer !== null) {
    clearTimeout(settingsTimer);
    settingsTimer = null;
  }
}

function clearWriteTimers() {
  for (const timer of writeTimers.values()) clearTimeout(timer);
  writeTimers.clear();
}

function clearProbeTimer(leg) {
  const timer = probeTimers.get(leg);
  if (timer !== undefined) clearTimeout(timer);
  probeTimers.delete(leg);
}

function clearProbeTimers() {
  for (const timer of probeTimers.values()) clearTimeout(timer);
  probeTimers.clear();
}

/**
 * A probe/save that never answers must not stay "testing…" forever. After
 * 10s the transient is released and the row says the check was not
 * confirmed; it keeps the last real result, never a made-up one.
 */
function armProbeTimer(leg, message) {
  clearProbeTimer(leg);
  const timer = setTimeout(() => {
    probeTimers.delete(leg);
    if (!testingLegs.has(leg)) return;
    testingLegs.delete(leg);
    probeAfterSave.delete(leg);
    keysError = message;
    renderKeys();
  }, 10_000);
  if (typeof timer.unref === 'function') timer.unref();
  probeTimers.set(leg, timer);
}

/** One relayed `{"keys": {...}}` frame. */
export function ingestKeys(payload) {
  clearTimer('keys');
  keysFrame = payload;
  keysState = keysSummary(payload);
  keysError = null;
  if (keysState.ok) {
    // A probe result always rides a real frame: clear the transient once the
    // frame carries one for that leg.
    for (const leg of Array.from(testingLegs)) {
      const row = keysState.legs.find((candidate) => candidate.leg === leg);
      if (row === null || row.probe !== null || !row.present) {
        testingLegs.delete(leg);
        clearProbeTimer(leg);
      }
    }
    // A saved key probes once its frame confirms it is present. A refused
    // write never gets a green from the old key: no probe is started.
    for (const leg of Array.from(probeAfterSave)) {
      const row = keysState.legs.find((candidate) => candidate.leg === leg);
      probeAfterSave.delete(leg);
      if (row !== null && row.present && row.probe === null) {
        startProbe(leg);
      } else if (row === null || !row.present) {
        testingLegs.delete(leg);
        clearProbeTimer(leg);
      }
    }
  } else {
    testingLegs.clear();
    probeAfterSave.clear();
    clearProbeTimers();
  }
  renderKeys();
}

/** One relayed `{"settings": {...}}` frame. */
export function ingestSettings(payload) {
  clearTimer('settings');
  settingsFrame = payload;
  settingsState = settingsSummary(payload);
  settingsError = null;
  // Only the field this frame actually reports on is confirmed. An unrelated
  // frame (a refresh, or another field's write) must not release a switch
  // whose own confirmation is still outstanding.
  const confirmed = settingsState.lastSave?.field ?? null;
  if (confirmed !== null) {
    const timer = writeTimers.get(confirmed);
    if (timer !== undefined) clearTimeout(timer);
    writeTimers.delete(confirmed);
    savingFields.delete(confirmed);
  }
  renderSettings();
}

/** A labelled keys failure (missing bridge, no frame in time). */
export function setKeysUnavailable(reason) {
  clearTimer('keys');
  keysFrame = null;
  keysState = keysUnavailable(reason);
  keysError = null;
  testingLegs.clear();
  probeAfterSave.clear();
  clearProbeTimers();
  renderKeys();
}

/** A labelled settings failure. */
export function setSettingsUnavailable(reason) {
  clearTimer('settings');
  clearWriteTimers();
  settingsFrame = null;
  settingsState = settingsUnavailable(reason);
  settingsError = null;
  savingFields.clear();
  renderSettings();
}

function armTimer(which) {
  clearTimer(which);
  const timer = setTimeout(() => {
    if (which === 'keys' && keysState === null) {
      setKeysUnavailable('the Agent Backend did not send a keys frame within 10s');
    }
    if (which === 'settings' && settingsState === null) {
      setSettingsUnavailable('the Agent Backend did not send a settings frame within 10s');
    }
  }, 10_000);
  if (typeof timer.unref === 'function') timer.unref();
  if (which === 'keys') keysTimer = timer;
  else settingsTimer = timer;
}

// --------------------------------------------------------------------------
// Commands
// --------------------------------------------------------------------------

function bridge() {
  return /** @type {any} */ (globalThis).__TAURI__;
}

function isDemo() {
  return demoActive;
}

async function invoke(command, args = {}) {
  const tauri = bridge();
  if (!tauri?.core?.invoke) throw new Error('no Desktop Shell bridge');
  return tauri.core.invoke(command, args);
}

function startProbe(leg) {
  testingLegs.add(leg);
  armProbeTimer(leg, 'The probe was not confirmed within 10s; the row keeps its last real result.');
  renderKeys();
  if (isDemo()) {
    demoProbe(leg);
    return;
  }
  invoke('keys_probe', { leg })
    .then(() => undefined)
    .catch((err) => {
      testingLegs.delete(leg);
      clearProbeTimer(leg);
      keysError = `The probe was not sent: ${errorText(err)}`;
      renderKeys();
    });
}

function demoProbe(leg) {
  const timer = setTimeout(() => {
    const frame = keysFrame;
    if (!frame?.keys) return;
    const row = frame.keys.legs.find((candidate) => candidate.leg === leg);
    if (!row) return;
    const rejected = demoKeysMode() === 'rejected' && leg === 'planner';
    row.last_probe = rejected
      ? { status: 'rejected', at: Date.now() / 1000, detail: 'HTTP 401: invalid api key' }
      : { status: 'ok', at: Date.now() / 1000, detail: null };
    testingLegs.delete(leg);
    clearProbeTimer(leg);
    ingestKeys(frame);
  }, 450);
  if (typeof timer.unref === 'function') timer.unref();
}

function errorText(err) {
  const message = err instanceof Error ? err.message : String(err);
  return message.length > 0 ? message : 'unknown error';
}

async function sendSetting(field, value) {
  savingFields.add(field);
  renderSettings();
  if (isDemo()) {
    demoSettingsSet(field, value);
    return;
  }
  try {
    await invoke('settings_set', { field, value });
  } catch (err) {
    savingFields.delete(field);
    settingsError = `Not saved — ${errorText(err)}`;
    renderSettings();
    return;
  }
  // The frame is the confirmation. If the backend accepted the command but
  // never answers, re-enable the switch and say the write is unconfirmed
  // rather than leaving the control stuck.
  const existing = writeTimers.get(field);
  if (existing !== undefined) clearTimeout(existing);
  const timer = setTimeout(() => {
    writeTimers.delete(field);
    if (!savingFields.has(field)) return;
    savingFields.delete(field);
    settingsError = 'Not saved — the Agent Backend did not confirm the write within 10s';
    renderSettings();
  }, 10_000);
  if (typeof timer.unref === 'function') timer.unref();
  writeTimers.set(field, timer);
}

function demoSettingsSet(field, value) {
  const frame = settingsFrame;
  if (!frame?.settings) {
    savingFields.clear();
    return;
  }
  frame.settings.values[field] = value;
  frame.settings.last_save = {
    field,
    saved: true,
    at: Date.now() / 1000,
    reason: null,
  };
  savingFields.clear();
  ingestSettings(frame);
}

async function saveKey() {
  const el = dom();
  const input = el.keyInput;
  const leg = dialogLeg;
  if (!input || !leg) return;
  const key = typeof input.value === 'string' ? input.value.trim() : '';
  if (key.length === 0) return;
  const mode = dialogMode;
  // Never leave the secret in the DOM, even for a failed command.
  input.value = '';
  if (el.keySave) el.keySave.disabled = true;
  closeDialog(el.keyDialog);
  testingLegs.add(leg);
  probeAfterSave.add(leg);
  armProbeTimer(
    leg,
    'The key save was not confirmed within 10s; the row keeps its last real state.',
  );
  renderKeys();
  if (isDemo()) {
    demoKeysSet(leg, key, mode);
    return;
  }
  try {
    await invoke('keys_set', { leg, key });
  } catch (err) {
    testingLegs.delete(leg);
    probeAfterSave.delete(leg);
    clearProbeTimer(leg);
    keysError = `The key was not saved: ${errorText(err)}`;
    renderKeys();
  }
}

function demoKeysSet(leg, key, _mode) {
  const frame = keysFrame;
  if (!frame?.keys) return;
  const row = frame.keys.legs.find((candidate) => candidate.leg === leg);
  if (!row) return;
  row.present = true;
  row.masked = `••••••••${key.slice(-4)}`;
  row.stored = true;
  row.source = 'key file';
  row.last_probe = null;
  frame.keys.stored = frame.keys.legs.filter((candidate) => candidate.stored).length;
  frame.keys.last_change = { leg, action: 'set', changed: true, reason: null };
  probeAfterSave.delete(leg);
  ingestKeys(frame);
  startProbe(leg);
}

async function removeKey() {
  const el = dom();
  const leg = removeLeg;
  if (!leg) return;
  closeDialog(el.removeDialog);
  removeLeg = null;
  if (isDemo()) {
    demoKeysRemove(leg);
    return;
  }
  try {
    await invoke('keys_remove', { leg });
  } catch (err) {
    keysError = `The key was not removed: ${errorText(err)}`;
    renderKeys();
  }
}

function demoKeysRemove(leg) {
  const frame = keysFrame;
  if (!frame?.keys) return;
  const row = frame.keys.legs.find((candidate) => candidate.leg === leg);
  if (!row) return;
  row.present = false;
  row.masked = null;
  row.stored = false;
  row.source = 'absent';
  row.last_probe = null;
  frame.keys.stored = frame.keys.legs.filter((candidate) => candidate.stored).length;
  frame.keys.last_change = { leg, action: 'remove', changed: true, reason: null };
  testingLegs.delete(leg);
  clearProbeTimer(leg);
  ingestKeys(frame);
}

// --------------------------------------------------------------------------
// Dialogs and controls
// --------------------------------------------------------------------------

function closeDialog(dialog) {
  if (dialog && typeof dialog.close === 'function') dialog.close();
}

function openKeyDialog(leg, mode) {
  const summary = keysState;
  const row = summary?.ok ? summary.legs.find((candidate) => candidate.leg === leg) : null;
  const el = dom();
  if (row === null || !el.keyDialog) return;
  dialogLeg = leg;
  dialogMode = mode;
  if (el.keyTitle) {
    el.keyTitle.textContent =
      mode === 'connect' ? `Connect a ${row.provider} key` : `Replace the ${row.provider} key`;
  }
  if (el.keySub) {
    el.keySub.textContent =
      mode === 'connect'
        ? `${row.env} · the key resolves for this leg only.`
        : 'The stored key is replaced; the previous key is deleted.';
  }
  if (el.keyInput) el.keyInput.value = '';
  if (el.keySave) el.keySave.disabled = true;
  if (typeof el.keyDialog.showModal === 'function') el.keyDialog.showModal();
}

function openRemoveDialog(leg) {
  const summary = keysState;
  const row = summary?.ok ? summary.legs.find((candidate) => candidate.leg === leg) : null;
  const el = dom();
  if (row === null || !el.removeDialog) return;
  removeLeg = leg;
  if (el.removeSub) el.removeSub.textContent = `${row.provider} · ${row.masked} · ${row.sourceText}`;
  if (typeof el.removeDialog.showModal === 'function') el.removeDialog.showModal();
}

function openVisionDialog(pending) {
  const el = dom();
  visionPending = pending;
  if (!el.visionDialog) return;
  if (typeof el.visionDialog.showModal === 'function') el.visionDialog.showModal();
}

function wireDialogs() {
  if (dialogsWired) return;
  const el = dom();
  dialogsWired = true;

  for (const button of qsa('[data-close-dialog]')) {
    button.addEventListener('click', () => {
      const dialog = button.closest ? button.closest('dialog') : null;
      closeDialog(dialog);
      if (dialog === el.visionDialog) {
        visionPending = false;
        renderSettings();
      }
    });
  }

  el.visionPreview?.addEventListener('click', () => openVisionDialog(false));
  el.visionConfirm?.addEventListener('click', () => {
    closeDialog(el.visionDialog);
    if (visionPending) {
      visionPending = false;
      sendSetting('vision_toggle', true);
    }
  });

  el.keyInput?.addEventListener('input', () => {
    if (el.keySave) {
      el.keySave.disabled = typeof el.keyInput.value !== 'string' || el.keyInput.value.trim() === '';
    }
  });
  el.keySave?.addEventListener('click', saveKey);
  el.keyDialog?.addEventListener('close', () => {
    if (el.keyInput) el.keyInput.value = '';
  });
  el.removeConfirm?.addEventListener('click', removeKey);
}

function wireToggles() {
  if (togglesWired) return;
  const el = dom();
  togglesWired = true;
  for (const toggle of el.toggles) {
    toggle.addEventListener('change', () => {
      const field = toggle.getAttribute('data-setting-toggle');
      if (field === 'vision_toggle') {
        if (toggle.checked === true) {
          // The disclosure comes before the enable; the switch stays where
          // the stored value put it until the dialog is confirmed.
          toggle.checked = false;
          openVisionDialog(true);
          return;
        }
        sendSetting(field, false);
        return;
      }
      sendSetting(field, toggle.checked === true);
    });
  }
}

function wireKeyActions() {
  for (const rowEl of qsa('[data-key-leg]')) {
    const leg = rowEl.getAttribute('data-key-leg');
    for (const button of Array.from(rowEl.querySelectorAll('[data-key-action]'))) {
      if (button._theraWired === true) continue;
      button._theraWired = true;
      button.addEventListener('click', () => {
        const action = button.getAttribute('data-key-action');
        if (action === 'connect') openKeyDialog(leg, 'connect');
        else if (action === 'replace') openKeyDialog(leg, 'replace');
        else if (action === 'remove') openRemoveDialog(leg);
        else if (action === 'test') startProbe(leg);
      });
    }
  }
}

async function copyPath(key, button) {
  const row = dataRow(settingsState, key);
  if (!row.copyable) return;
  let ok = false;
  try {
    const clipboard = /** @type {any} */ (globalThis).navigator?.clipboard;
    if (clipboard && typeof clipboard.writeText === 'function') {
      await clipboard.writeText(row.absolute);
      ok = true;
    }
  } catch {
    ok = false;
  }
  if (button._theraCopyTimer) clearTimeout(button._theraCopyTimer);
  button.textContent = ok ? 'Copied' : 'Copy failed';
  button.className = ok ? 'btn btn-sm copied' : 'btn btn-sm';
  const timer = setTimeout(() => {
    button.textContent = 'Copy path';
    button.className = 'btn btn-sm';
    button._theraCopyTimer = null;
  }, 1600);
  if (typeof timer.unref === 'function') timer.unref();
  button._theraCopyTimer = timer;
}

function wireCopy() {
  if (copyWired) return;
  copyWired = true;
  for (const button of qsa('[data-copy-path]')) {
    button.addEventListener('click', () => {
      const key = button.getAttribute('data-copy-path');
      copyPath(key, button);
    });
  }
}

function wireToc() {
  if (tocWired) return;
  const el = dom();
  const toc = qs('.settings-toc');
  if (!toc || !el.main) return;
  tocWired = true;
  const links = Array.from(toc.querySelectorAll('a'));
  const sections = links
    .map((link) => document.getElementById(String(link.getAttribute('href')).replace(/^#/, '')))
    .filter((section) => section !== null);
  if (sections.length === 0) return;
  const update = () => {
    const top = (el.main.scrollTop ?? 0) + 120;
    let current = sections[0];
    for (const section of sections) {
      if ((section.offsetTop ?? 0) <= top) current = section;
    }
    for (const link of links) {
      if (current !== null && link.getAttribute('href') === `#${current.id}`) {
        link.setAttribute('aria-current', 'location');
      } else {
        link.removeAttribute('aria-current');
      }
    }
  };
  el.main.addEventListener('scroll', update);
  update();
}

// --------------------------------------------------------------------------
// Theme / demo / boot
// --------------------------------------------------------------------------

function currentTheme() {
  const root = document.documentElement;
  return root?.dataset?.theme === 'light' ? 'light' : 'dark';
}

function applyTheme(theme) {
  const next = theme === 'light' ? 'light' : 'dark';
  if (document.documentElement) document.documentElement.dataset.theme = next;
  const label = document.getElementById('theme-label');
  if (label) label.textContent = next === 'dark' ? 'Light' : 'Dark';
  return next;
}

function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  applyTheme(next);
  try {
    localStorage.setItem('thera-theme', next);
  } catch {
    // Storage can be unavailable: the theme still applies for this session.
  }
}

function wireTheme() {
  if (themeWired) return;
  const button = document.getElementById('theme-toggle');
  if (!button) return;
  themeWired = true;
  button.addEventListener('click', toggleTheme);
  applyTheme(currentTheme());
}

export function demoConfig(search = location.search) {
  const params = new URLSearchParams(search);
  const raw = params.get('demo');
  const enabled =
    raw !== null && raw.trim().toLowerCase() !== '0' && raw.trim().toLowerCase() !== 'false';
  return { enabled, params };
}

function demoKeysMode() {
  const mode = new URLSearchParams(location.search).get('keys');
  return mode === 'absent' || mode === 'rejected' ? mode : 'ok';
}

/** Test seam: return the page to its pre-frame state and re-render it. */
export function reset() {
  keysFrame = null;
  settingsFrame = null;
  keysState = null;
  settingsState = null;
  keysError = null;
  settingsError = null;
  demoActive = false;
  testingLegs.clear();
  probeAfterSave.clear();
  savingFields.clear();
  clearWriteTimers();
  clearProbeTimers();
  dialogLeg = null;
  removeLeg = null;
  visionPending = false;
  themeWired = false;
  togglesWired = false;
  dialogsWired = false;
  copyWired = false;
  tocWired = false;
  clearTimer('keys');
  clearTimer('settings');
  if (typeof document === 'undefined') return;
  renderAll();
}

/** Boot: render the shell, then wire demo or the real shell bridge. */
export async function start() {
  renderAll();
  wireDialogs();
  wireToggles();
  wireKeyActions();
  wireCopy();
  wireToc();
  wireTheme();

  const tauri = bridge();
  const liveBridge = Boolean(tauri?.event?.listen && tauri?.core?.invoke);
  const { enabled, params } = demoConfig();
  // A real shell always wins: canned frames must never masquerade as live
  // state just because the URL carries a review hook.
  demoActive = enabled && !liveBridge;
  if (demoActive) {
    ingestSettings(demoSettingsFrame());
    ingestKeys(demoKeysFrame(demoKeysMode()));
    const keyHook = params.get('key');
    if (keyHook === 'connect') {
      const leg = keysState?.legs.find((row) => !row.present)?.leg ?? KEY_LEGS[0];
      openKeyDialog(leg, 'connect');
    } else if (keyHook === 'remove') {
      openRemoveDialog('planner');
    }
    return;
  }

  if (!liveBridge) {
    const reason =
      'no Desktop Shell bridge — Settings cannot read or write its files. Restart Thera.';
    console.error('[thera-settings] no Desktop Shell bridge (window.__TAURI__ missing)');
    setKeysUnavailable(reason);
    setSettingsUnavailable(reason);
    return;
  }

  try {
    await tauri.event.listen(KEYS_EVENT_NAME, (event) => ingestKeys(event.payload));
    await tauri.event.listen(SETTINGS_EVENT_NAME, (event) => ingestSettings(event.payload));
  } catch (err) {
    const reason = `the Desktop Shell could not subscribe to settings frames: ${errorText(err)}`;
    console.error('[thera-settings] subscribe failed', err);
    setKeysUnavailable(reason);
    setSettingsUnavailable(reason);
    return;
  }

  try {
    await invoke('settings_status');
    armTimer('settings');
  } catch (err) {
    setSettingsUnavailable(`the Agent Backend did not answer the settings query: ${errorText(err)}`);
  }
  try {
    await invoke('keys_status');
    armTimer('keys');
  } catch (err) {
    setKeysUnavailable(`the Agent Backend did not answer the keys query: ${errorText(err)}`);
  }
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('providers')) {
  start();
}
