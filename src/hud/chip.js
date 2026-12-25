/**
 * Thera — the chip window.
 *
 * A second view of the same `hud-event` stream the console consumes. The
 * state decisions live in chip-view.js (tested in ../test/chip-view.test.mjs);
 * this file only renders them and sends real commands.
 *
 * There is deliberately no microphone button. The app has no live
 * mic-toggle command, so a mic control here would be a dead button that
 * promises capture it cannot start. Voice starts in the console; the chip's
 * job is to show state and accept typed goals.
 */

import {
  chipPresentation,
  errorText,
  initialChip,
  reduceChip,
  resizeFailure,
  sendFailure,
  shortcutHint,
  shortcutNote,
} from './chip-view.js';
import { demoConfig, demoEvent } from './chip-demo.js';

/** The channel the Rust shell pushes `HudEvent`s on. */
export const HUD_EVENT_NAME = 'hud-event';

/** @type {{state: 'idle'|'listening'|'executing'|'goal', goal: string|null}} */
let chip = initialChip();
let composerOpen = false;
let demoActive = false;
/** @type {{registered: boolean, accelerator: string, reason: string|null}|null} */
let shortcutStatus = null;
let shortcutError = null;
/** A failed send/resize/open, shown until the next real action. */
let actionNote = null;

let wired = false;

function qs(id) {
  return typeof document === 'undefined' ? null : document.getElementById(id);
}

function dom() {
  return {
    shell: qs('chip-shell'),
    pill: /** @type {HTMLButtonElement|null} */ (qs('chip')),
    dot: qs('chip-dot'),
    bars: qs('chip-bars'),
    spinner: qs('chip-spin'),
    label: qs('chip-label'),
    composer: qs('mini-composer'),
    caption: qs('composer-state'),
    input: /** @type {HTMLInputElement|null} */ (qs('quick-goal')),
    send: /** @type {HTMLButtonElement|null} */ (qs('quick-send')),
    openConsole: /** @type {HTMLButtonElement|null} */ (qs('open-console')),
    hint: qs('shortcut-hint'),
    note: qs('chip-note'),
    shortcutNote: qs('shortcut-note'),
  };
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

function show(node, visible, text) {
  if (!node) return;
  node.hidden = !visible;
  if (visible && text !== undefined) node.textContent = text;
}

/** Draw the current view. Never invents a label the frame did not provide. */
function render() {
  const el = dom();
  const view = chipPresentation(chip);
  if (el.pill) {
    el.pill.dataset.state = view.state;
    el.pill.setAttribute('aria-label', view.aria);
    show(el.dot, view.dot);
    show(el.bars, view.bars);
    show(el.spinner, view.spinner);
    show(el.label, view.label !== null, view.label ?? '');
    el.pill.setAttribute('aria-expanded', String(composerOpen));
  }
  if (el.shell) el.shell.dataset.composer = composerOpen ? 'open' : 'closed';
  show(el.composer, composerOpen);
  // The composer caption carries the same state colour as the pill: amber
  // only while listening, teal while executing a goal, faint when idle.
  if (el.composer) el.composer.dataset.state = view.state;
  if (el.caption) {
    const caption =
      chip.state === 'listening'
        ? 'listening'
        : chip.state === 'executing' || chip.state === 'goal'
          ? 'working'
          : 'idle';
    el.caption.textContent = caption;
  }
  show(el.note, actionNote !== null, actionNote ?? '');
  show(el.shortcutNote, shortcutError !== null, shortcutError ?? '');
  show(el.hint, shortcutHint(shortcutStatus) !== null, shortcutHint(shortcutStatus) ?? '');
}

/** Fold one real frame into the chip. */
export function ingest(event) {
  chip = reduceChip(chip, event);
  render();
}

/** @param {{registered: boolean, accelerator: string, reason: string|null}} status */
export function applyShortcutStatus(status) {
  shortcutStatus = status;
  const refused = shortcutNote(status);
  // A refusal is data and is named; the hint stays absent.
  shortcutError = refused;
  render();
}

/** @param {string} reason */
export function applyShortcutError(reason) {
  shortcutStatus = null;
  shortcutError = reason;
  render();
}

/** Test/nav seam: return the page to its pre-frame state. */
export function reset() {
  chip = initialChip();
  composerOpen = false;
  demoActive = false;
  shortcutStatus = null;
  shortcutError = null;
  actionNote = null;
  wired = false;
  if (typeof document !== 'undefined') render();
}

export function openComposer() {
  composerOpen = true;
  actionNote = null;
  render();
  const el = dom();
  if (el.input?.focus) el.input.focus();
}

/**
 * Close the composer and shrink the window back to the pill. A refused
 * shrink is named but the composer still closes: hiding the controls is the
 * safe half, and a taller empty window is not a lie about state.
 */
export async function closeComposer() {
  if (!composerOpen) return;
  if (!demoActive) {
    try {
      await invoke('chip_set_composer', { open: false });
    } catch (err) {
      actionNote = resizeFailure(err);
    }
  }
  composerOpen = false;
  render();
}

/**
 * Open/close the quick composer. The window must really grow: if the shell
 * refuses the resize, the composer stays closed and the refusal is named,
 * because a composer clipped by an 84px window would be unusable.
 */
export async function toggleComposer() {
  const next = !composerOpen;
  const el = dom();
  if (demoActive) {
    composerOpen = next;
    actionNote = null;
    render();
    if (next) el.input?.focus?.();
    return;
  }
  try {
    await invoke('chip_set_composer', { open: next });
  } catch (err) {
    actionNote = resizeFailure(err);
    composerOpen = false;
    render();
    return;
  }
  composerOpen = next;
  actionNote = null;
  render();
  if (next) el.input?.focus?.();
}

/**
 * Send the trimmed goal with `hud_invoke`. The field clears only after the
 * shell accepts; a refusal keeps the text and says what happened. Demo never
 * pretends to send.
 */
export async function sendGoal() {
  const el = dom();
  const goal = typeof el.input?.value === 'string' ? el.input.value.trim() : '';
  if (goal.length === 0) return false;
  if (demoActive) {
    actionNote = 'Demo — this goal was not sent.';
    render();
    return false;
  }
  try {
    await invoke('hud_invoke', { goal });
  } catch (err) {
    actionNote = sendFailure(err);
    render();
    return false;
  }
  if (el.input) el.input.value = '';
  actionNote = null;
  render();
  return true;
}

/** The chip's real "open the console" action. */
export async function openConsole() {
  if (demoActive) {
    actionNote = 'Demo — the console was not opened.';
    render();
    return false;
  }
  try {
    await invoke('show_console');
  } catch (err) {
    actionNote = `Console not opened — ${errorText(err)}`;
    render();
    return false;
  }
  actionNote = null;
  render();
  return true;
}

async function loadShortcutStatus() {
  try {
    const status = await invoke('chip_status');
    applyShortcutStatus(status);
  } catch (err) {
    applyShortcutError(`Shortcut state unavailable — ${errorText(err)}`);
  }
}

function wire() {
  if (wired) return;
  const el = dom();
  if (!el.pill) return;
  wired = true;

  el.pill.addEventListener('click', () => {
    toggleComposer();
  });
  el.send?.addEventListener('click', () => {
    sendGoal();
  });
  el.openConsole?.addEventListener('click', () => {
    openConsole();
  });
  el.input?.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      sendGoal();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      closeComposer();
    }
  });
  if (typeof document.addEventListener === 'function') {
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (!composerOpen) return;
      event.preventDefault();
      closeComposer();
    });
  }
}

/** Boot: render the idle pill, then wire demo or the real shell bridge. */
export async function start() {
  render();
  wire();

  const { enabled, state, composerOpen: wantComposer } = demoConfig(
    typeof location === 'undefined' ? '' : location.search,
  );
  // A real shell always wins: a review hook must never override live state.
  demoActive = enabled && !liveBridge();

  if (demoActive) {
    const event = demoEvent(state);
    if (event !== null) ingest(event);
    if (wantComposer) openComposer();
    return;
  }

  const tauri = bridge();
  if (!liveBridge()) {
    applyShortcutError(
      'No Desktop Shell bridge — the chip cannot follow HUD state or send goals. Restart Thera.',
    );
    return;
  }

  try {
    await tauri.event.listen(HUD_EVENT_NAME, (event) => ingest(event.payload));
  } catch (err) {
    applyShortcutError(`HUD state unavailable — ${errorText(err)}`);
  }
  await loadShortcutStatus();
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('chip')) {
  start();
}
