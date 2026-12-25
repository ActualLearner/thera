/**
 * Thera — First run wiring (ticket 28).
 *
 * Three reversible choices, each over the same real frames the Settings page
 * reads: `settings-event` for the voice switch and the memory path, and
 * `keys-event` for the provider legs. The marker is Desktop Shell-owned
 * (`first_run_status` / `first_run_complete`), never a settings field.
 *
 * All decisions about what a state means live in first-run-view.js and
 * settings-view.js (tested in ../test/first-run-view.test.mjs and
 * settings-view.test.mjs). This file only renders them and sends commands.
 *
 * Honesty rules kept here:
 *   - a missing bridge or a rejected command is labelled, never painted as a
 *     clean state;
 *   - a boot-only voice write says `applies next launch`;
 *   - a marker write that did not verify keeps the page open with
 *     `Not saved — <reason>`;
 *   - demo mode never writes the marker and never claims a save.
 */

import {
  CONSOLE_HREF,
  PROVIDERS_HREF,
  markerNote,
  memoryRow,
  providerRow,
  saveOutcome,
  voiceNote,
  voiceState,
} from './first-run-view.js';
import { keysSummary, settingsSummary } from './settings-view.js';
import { shortcutHint } from './chip-view.js';
import { demoKeysFrame, demoSettingsFrame } from './settings-demo.js';

export const SETTINGS_EVENT_NAME = 'settings-event';
export const KEYS_EVENT_NAME = 'keys-event';

/** Fields this page needs from the settings frame. */
const VOICE_FIELD = 'voice_capture';
const LEGS = ['stt', 'classifier', 'planner'];

let settingsState = settingsSummary(null);
let keysState = keysSummary(null);
let markerStatus = null;
/** @type {{registered: boolean, accelerator: string, reason: string|null}|null} */
let chipStatus = null;
let demoActive = false;

let settingsLoadError = null;
let keysError = null;
let voiceError = null;
let voiceSaving = false;
let markerError = null;
let saveText = null;
let saveTone = 'warn';

let voiceTimer = null;
let themeWired = false;
let controlsWired = false;
let scrollWired = false;

function qs(id) {
  return typeof document === 'undefined' ? null : document.getElementById(id);
}

function show(node, visible, text) {
  if (!node) return;
  node.hidden = !visible;
  if (visible && text !== undefined) node.textContent = text;
}

function errorText(err) {
  if (err === null || err === undefined) return 'the Desktop Shell gave no reason';
  if (typeof err === 'string') return err;
  if (typeof err === 'object' && 'message' in err) return String(err.message);
  return String(err);
}

function bridge() {
  return /** @type {any} */ (globalThis).__TAURI__;
}

function liveBridge() {
  const tauri = bridge();
  return Boolean(tauri?.event?.listen && tauri?.core?.invoke);
}

async function invoke(command, args = {}) {
  const tauri = bridge();
  if (!tauri?.core?.invoke) throw new Error('no Desktop Shell bridge');
  return tauri.core.invoke(command, args);
}

function clearTimer(timer) {
  if (timer !== null) clearTimeout(timer);
  return null;
}

// --------------------------------------------------------------------------
// Voice
// --------------------------------------------------------------------------

function renderVoice() {
  const row = voiceState(settingsState);
  const toggle = /** @type {HTMLInputElement|null} */ (qs('voice-toggle'));
  if (toggle) {
    toggle.checked = row.value === true;
    toggle.disabled = row.disabled || voiceSaving;
  }

  let tag = row.tag;
  if (voiceSaving) tag = { text: 'saving…', tone: 'warn' };
  const tagNode = qs('voice-tag');
  if (tagNode) {
    show(tagNode, tag !== null, tag?.text ?? '');
    tagNode.className = tag === null ? 'tag warn' : `tag ${tag.tone}`;
  }

  const note = voiceError ?? settingsLoadError ?? voiceNote(settingsState);
  const noteNode = qs('voice-note');
  if (noteNode) {
    show(noteNode, note !== null, note?.text ?? '');
    noteNode.className = note === null ? 'section-note' : `section-note ${note.tone}`;
  }
}

async function writeVoice(next) {
  if (demoActive) {
    // The switch still moves for review, but no write happened and the note
    // says so. Demo frames are canned; nothing claims a stored value.
    voiceError = {
      tone: 'warn',
      text: 'Demo — voice_capture was not saved. The switch is showing your click, not the store.',
    };
    renderAll();
    return false;
  }
  voiceSaving = true;
  voiceError = null;
  voiceTimer = clearTimer(voiceTimer);
  renderAll();
  try {
    await invoke('settings_set', { field: VOICE_FIELD, value: next === true });
  } catch (err) {
    voiceSaving = false;
    voiceError = { tone: 'warn', text: `Not saved — ${errorText(err)}` };
    renderAll();
    return false;
  }
  // The frame is the confirmation. If it never arrives, say the write is
  // unconfirmed and re-enable the switch instead of leaving it stuck.
  voiceTimer = setTimeout(() => {
    voiceSaving = false;
    voiceError = {
      tone: 'warn',
      text: 'Not confirmed — no settings frame arrived within 10s; the switch keeps the last frame value.',
    };
    renderAll();
  }, 10_000);
  if (typeof voiceTimer.unref === 'function') voiceTimer.unref();
  return true;
}

// --------------------------------------------------------------------------
// Memory
// --------------------------------------------------------------------------

function renderMemory() {
  const row = memoryRow(settingsState);
  const path = qs('memory-path');
  if (path) path.textContent = row.display;
  const copy = /** @type {HTMLButtonElement|null} */ (qs('memory-copy'));
  if (copy) copy.disabled = !row.copyable;
}

async function copyMemoryPath(button) {
  const row = memoryRow(settingsState);
  if (!row.copyable) return false;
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
  const node = button ?? qs('memory-copy');
  if (node) {
    node.textContent = ok ? 'Copied' : 'Copy failed';
    node.className = ok ? 'btn btn-sm copied' : 'btn btn-sm';
    const timer = setTimeout(() => {
      node.textContent = 'Copy path';
      node.className = 'btn btn-sm';
    }, 1600);
    if (typeof timer.unref === 'function') timer.unref();
  }
  return ok;
}

// --------------------------------------------------------------------------
// Providers
// --------------------------------------------------------------------------

function renderProviders() {
  for (const id of LEGS) {
    const leg = keysState.legs.find((row) => row.leg === id) ?? null;
    const row = providerRow(leg);
    const name = qs(`provider-${id}-name`);
    if (name) name.textContent = row.provider ?? name.textContent;
    const env = qs(`provider-${id}-env`);
    if (env && row.env) env.textContent = row.env;
    const tag = qs(`provider-${id}-tag`);
    if (tag) {
      const text = keysState.ok ? row.tag : 'unavailable';
      tag.textContent = text;
      tag.className = keysState.ok ? `tag ${row.tone}` : 'tag stop';
    }
    const detail = qs(`provider-${id}-detail`);
    if (detail) {
      const text = keysState.ok ? row.detail : null;
      show(detail, typeof text === 'string' && text.length > 0, text ?? '');
    }
    const action = /** @type {HTMLAnchorElement|null} */ (qs(`provider-${id}-action`));
    if (action) {
      const offer = keysState.ok && (row.connect || row.manage);
      action.hidden = !offer;
      if (offer) {
        action.textContent = row.present ? 'Manage in Settings' : 'Connect';
        action.href = row.href ?? PROVIDERS_HREF;
      }
    }
  }
  const note = keysError ?? (keysState.ok ? null : keysState.reason);
  const noteNode = qs('providers-note');
  if (noteNode) {
    show(noteNode, typeof note === 'string' && note.length > 0, note ?? '');
    noteNode.className = 'section-note warn';
  }
}

// --------------------------------------------------------------------------
// Marker + dock
// --------------------------------------------------------------------------

function renderMarker() {
  let note = markerError !== null
    ? { tone: 'warn', text: markerError }
    : markerNote(markerStatus);
  if (
    note === null &&
    markerStatus !== null &&
    markerStatus.completed === false &&
    typeof markerStatus.reason === 'string' &&
    markerStatus.reason.length > 0
  ) {
    // An unreadable marker is not a first boot. The gate fails open to the
    // console; if this page is opened directly it names the read failure.
    note = { tone: 'warn', text: `Setup state unreadable — ${markerStatus.reason}` };
  }
  const node = qs('marker-note');
  if (!node) return;
  show(node, note !== null, note?.text ?? '');
  node.className = note === null ? 'section-note' : `section-note ${note.tone}`;
}

function renderDock() {
  const node = qs('save-note');
  if (node) {
    show(node, saveText !== null, saveText ?? '');
    node.className = saveText === null ? 'after' : `after ${saveTone}`;
  }
  // The dock only promises the accelerator the shell reports as registered.
  // A refusal (or an unread status) renders nothing rather than a dead hint.
  const accelerator = shortcutHint(chipStatus);
  const hint = qs('shortcut-hint');
  if (hint) hint.hidden = accelerator === null;
  const key = qs('shortcut-key');
  if (key && accelerator !== null) key.textContent = accelerator;
}

function setSaveNote(text, tone = 'warn') {
  saveText = text;
  saveTone = tone;
  renderDock();
}

async function saveAndStart() {
  const button = /** @type {HTMLButtonElement|null} */ (qs('start-console'));
  if (demoActive) {
    // Demo must never write the marker. Say so instead of navigating on a
    // save that did not happen.
    setSaveNote(
      'Demo — the first-run marker was not written. Setup will appear again on a real launch.',
    );
    return false;
  }
  if (button) {
    button.disabled = true;
    button.textContent = 'Starting…';
  }
  try {
    const result = await invoke('first_run_complete');
    const outcome = saveOutcome(result);
    if (outcome.saved) {
      if (typeof location !== 'undefined') location.href = CONSOLE_HREF;
      return true;
    }
    setSaveNote(outcome.text ?? 'Not saved — the marker was not written.');
  } catch (err) {
    setSaveNote(`Not saved — ${errorText(err)}`);
  }
  if (button) {
    button.disabled = false;
    button.textContent = 'Start with the console →';
  }
  return false;
}

// --------------------------------------------------------------------------
// Render + ingest
// --------------------------------------------------------------------------

function renderAll() {
  renderVoice();
  renderMemory();
  renderProviders();
  renderMarker();
  renderDock();
}

/** Fold one `settings` frame; clears any write transient it confirms. */
export function ingestSettings(payload) {
  settingsState = settingsSummary(payload);
  settingsLoadError = null;
  voiceSaving = false;
  voiceTimer = clearTimer(voiceTimer);
  voiceError = null;
  renderAll();
}

/** Fold one `keys` frame. */
export function ingestKeys(payload) {
  keysState = keysSummary(payload);
  keysError = null;
  renderAll();
}

/** Set the marker answer (used by boot and tests). */
export function applyMarker(status) {
  markerStatus = status;
  markerError = null;
  renderAll();
}

/** Test seam: return the page to its pre-frame state. */
export function reset() {
  settingsState = settingsSummary(null);
  keysState = keysSummary(null);
  markerStatus = null;
  chipStatus = null;
  demoActive = false;
  settingsLoadError = null;
  keysError = null;
  voiceError = null;
  voiceSaving = false;
  markerError = null;
  saveText = null;
  saveTone = 'warn';
  voiceTimer = clearTimer(voiceTimer);
  themeWired = false;
  controlsWired = false;
  scrollWired = false;
  if (typeof document !== 'undefined') renderAll();
}

// --------------------------------------------------------------------------
// Theme / demo
// --------------------------------------------------------------------------

function currentTheme() {
  return document.documentElement?.dataset?.theme === 'light' ? 'light' : 'dark';
}

function applyTheme(theme) {
  const next = theme === 'light' ? 'light' : 'dark';
  if (document.documentElement) document.documentElement.dataset.theme = next;
  const label = qs('theme-label');
  if (label) label.textContent = next === 'dark' ? 'Light' : 'Dark';
}

function wireTheme() {
  if (themeWired) return;
  const button = qs('theme-toggle');
  if (!button) return;
  themeWired = true;
  button.addEventListener('click', () => {
    const next = currentTheme() === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    try {
      localStorage.setItem('thera-theme', next);
    } catch {
      // Storage can be unavailable: the theme still applies this session.
    }
  });
  applyTheme(currentTheme());
}

export function demoConfig(search = typeof location === 'undefined' ? '' : location.search) {
  const params = new URLSearchParams(search);
  const raw = params.get('demo');
  return {
    enabled:
      raw !== null && raw.trim().toLowerCase() !== '0' && raw.trim().toLowerCase() !== 'false',
    keysMode: params.get('keys') === 'absent' ? 'absent' : params.get('keys') === 'rejected' ? 'rejected' : 'ok',
  };
}

// --------------------------------------------------------------------------
// Wiring + boot
// --------------------------------------------------------------------------

function wireControls() {
  if (controlsWired) return;
  controlsWired = true;

  const toggle = /** @type {HTMLInputElement|null} */ (qs('voice-toggle'));
  toggle?.addEventListener('change', () => {
    writeVoice(toggle.checked === true);
  });

  const copy = qs('memory-copy');
  copy?.addEventListener('click', () => {
    copyMemoryPath(copy);
  });

  const start = qs('start-console');
  start?.addEventListener('click', () => {
    saveAndStart();
  });
}

function wireScrollspy() {
  if (scrollWired) return;
  const main = qs('main');
  const sections = ['voice', 'memory', 'providers']
    .map((id) => qs(id))
    .filter((section) => section !== null);
  const links = ['voice', 'memory', 'providers'].map((id) => qs(`setup-link-${id}`));
  if (!main || sections.length === 0) return;
  scrollWired = true;
  const update = () => {
    let current = sections[0].id;
    for (const section of sections) {
      if (main.scrollTop >= section.offsetTop - 24) current = section.id;
    }
    for (const link of links) {
      if (!link) continue;
      if (link.getAttribute('href') === `#${current}`) link.classList.add('is-current');
      else link.classList.remove('is-current');
    }
  };
  main.addEventListener('scroll', update);
  update();
}

/** Boot: render, then wire demo or the real shell bridge. */
export async function start() {
  renderAll();
  wireControls();
  wireTheme();
  wireScrollspy();

  const { enabled, keysMode } = demoConfig();
  // A real shell always wins: canned frames must never masquerade as live
  // state just because the URL carries a review hook.
  demoActive = enabled && !liveBridge();
  if (demoActive) {
    ingestSettings(demoSettingsFrame());
    ingestKeys(demoKeysFrame(keysMode));
    return;
  }

  if (!liveBridge()) {
    const reason =
      'No Desktop Shell bridge — setup cannot read or write its files. Restart Thera.';
    console.error('[thera-first-run] no Desktop Shell bridge (window.__TAURI__ missing)');
    settingsLoadError = { tone: 'warn', text: reason };
    keysError = reason;
    markerError = reason;
    renderAll();
    return;
  }

  const tauri = bridge();
  try {
    await tauri.event.listen(SETTINGS_EVENT_NAME, (event) => ingestSettings(event.payload));
    await tauri.event.listen(KEYS_EVENT_NAME, (event) => ingestKeys(event.payload));
  } catch (err) {
    const reason = `the Desktop Shell could not subscribe to setup frames: ${errorText(err)}`;
    settingsLoadError = { tone: 'warn', text: reason };
    keysError = reason;
    renderAll();
    return;
  }

  try {
    await invoke('settings_status');
  } catch (err) {
    settingsLoadError = {
      tone: 'warn',
      text: `Settings unavailable — ${errorText(err)}`,
    };
    renderAll();
  }
  try {
    await invoke('keys_status');
  } catch (err) {
    keysError = `Keys unavailable — ${errorText(err)}`;
    renderAll();
  }
  try {
    applyMarker(await invoke('first_run_status'));
  } catch (err) {
    markerError = `Setup state unreadable — ${errorText(err)}`;
    renderAll();
  }
  try {
    chipStatus = await invoke('chip_status');
  } catch {
    // A shortcut hint is optional; an unavailable status renders no hint.
    chipStatus = null;
  }
  renderDock();
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('voice')) {
  start();
}
