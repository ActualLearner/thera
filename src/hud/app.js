/**
 * Thera HUD — DOM wiring.
 *
 * Three event sources, one sink:
 *   - real mode: the Rust shell pushes `HudEvent`s over `hud-event`,
 *     Deferred Queue snapshots (relayed from the Agent Backend sidecar) over
 *     `queue-event`, and chat/audit records over `chat-event`.
 *   - demo mode: `?demo=1` (or `?demo=<speed>`) replays the canned script in
 *     demo.js, so the HUD is verifiable by just opening index.html in a browser.
 *
 * All state lives in reduce.js (HUD view), queue.js (Deferred Queue), and
 * chat.js (chat/audit records); this file only turns that state into DOM.
 */

import {
  STATE_PRESENTATION,
  initialView,
  reduce,
  statusLine,
} from './reduce.js';
import { emptyQueue, cancelGoal, snapshot as snapshotQueue } from './queue.js';
import { appendRecord, initialChat, recordLine } from './chat.js';
import { latestVision, renderVision } from './vision.js';
import { replayDemo } from './demo.js';

/** Names emitted from Rust via `app.emit(...)`; see src-tauri/src/ipc.rs. */
export const HUD_EVENT_NAME = 'hud-event';
export const QUEUE_EVENT_NAME = 'queue-event';
export const CHAT_EVENT_NAME = 'chat-event';

/** The DOM handles, resolved lazily so this module can be imported in a
 * non-browser environment (tests) without throwing. */
function dom() {
  return {
    hud: /** @type {HTMLElement} */ (document.getElementById('hud')),
    status: document.getElementById('status'),
    transcript: document.getElementById('transcript'),
    log: document.getElementById('log'),
    logEmpty: document.getElementById('log-empty'),
    chat: document.getElementById('chat'),
    chatEmpty: document.getElementById('chat-empty'),
    queue: document.getElementById('queue'),
    queueEmpty: document.getElementById('queue-empty'),
    demo: /** @type {HTMLButtonElement} */ (document.getElementById('demo-toggle')),
  };
}

/** @type {import('./reduce.js').HudView} */
let view = initialView();

/** The Deferred Queue (see queue.js). */
let deferredQueue = emptyQueue();

/** The chat / audit record stream, oldest first (see chat.js). */
let chat = initialChat();

/**
 * Render the whole view — cheap enough for a tray HUD, and avoids subtle
 * partial-update bugs. The chat, log and queue are the only growing lists.
 */
function render() {
  const el = dom();
  const pres = STATE_PRESENTATION[view.state];
  el.hud.dataset.state = view.state;
  el.hud.dataset.tone = pres.tone;
  el.status.textContent = statusLine(view);

  if (view.transcript) {
    el.transcript.textContent = view.transcript;
    el.transcript.hidden = false;
  } else {
    el.transcript.hidden = true;
  }

  el.log.replaceChildren(...view.log.map(logRow));
  el.logEmpty.hidden = view.log.length > 0;

  el.chat.replaceChildren(...chat.map(chatRow));
  el.chatEmpty.hidden = chat.length > 0;
  renderVision(latestVision(chat));

  el.queue.replaceChildren(...deferredQueue.goals.map((g) => queueRow(g)));
  el.queueEmpty.hidden = deferredQueue.goals.length > 0;
}

/** @param {import('./reduce.js').LogEntry} entry */
function logRow(entry) {
  const li = document.createElement('li');
  li.dataset.state = entry.state;

  const t = document.createElement('span');
  t.className = 't';
  t.textContent = formatClock(entry.at);

  const s = document.createElement('span');
  s.className = 's';
  s.textContent = STATE_PRESENTATION[entry.state].label;

  const m = document.createElement('span');
  m.className = 'm';
  m.textContent = entry.text;

  li.append(t, s, m);
  return li;
}

/**
 * One chat/audit record row. Records carry epoch-seconds timestamps (the same
 * unit as Episodes rows); `formatClock` takes epoch milliseconds.
 * @param {import('./chat.js').ChatRecord} record
 */
function chatRow(record) {
  const li = document.createElement('li');
  li.dataset.kind = record.kind;
  li.dataset.recordId = record.id;
  const ok =
    record.kind === 'action'
      ? record.ok
      : record.kind === 'verdict'
        ? record.succeeded
        : null;
  if (ok !== null) li.dataset.ok = String(ok);

  const { label, text } = recordLine(record);

  const t = document.createElement('span');
  t.className = 't';
  t.textContent = formatClock(record.timestamp * 1000);

  const s = document.createElement('span');
  s.className = 's';
  s.textContent = label;

  const m = document.createElement('span');
  m.className = 'm';
  m.textContent = text;

  li.append(t, s, m);
  return li;
}

/** Wall-clock time for a log row; `at` is epoch milliseconds. */
function formatClock(at) {
  return new Date(at).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
}

/** @param {{id: string, goal: string}} item */
function queueRow(item) {
  const li = document.createElement('li');
  li.dataset.goalId = item.id;

  const g = document.createElement('span');
  g.className = 'g';
  g.textContent = item.goal;

  const cancel = document.createElement('button');
  cancel.type = 'button';
  cancel.className = 'hud__cancel';
  cancel.textContent = 'Cancel';
  cancel.dataset.goalId = item.id;
  cancel.setAttribute('aria-label', `Cancel queued goal: ${item.goal}`);
  cancel.addEventListener('click', () => onQueueCancel(item.id));

  li.append(g, cancel);
  return li;
}

/** One queue cancel: optimistic local update, then tell the Agent Backend. */
function onQueueCancel(id) {
  deferredQueue = cancelGoal(deferredQueue, id);
  render();
  // Best-effort: the shell decides whether the sidecar is alive. The next
  // `queue-event` snapshot from the backend is the source of truth.
  invokeShell('cancel_goal', { goalId: id }).catch((err) => {
    console.error('[thera-hud] cancel_goal failed', err);
  });
}

/**
 * Call a Desktop Shell command via Tauri. Resolves to null when not running
 * inside Tauri (e.g. opened as a file:// page in demo mode).
 */
async function invokeShell(cmd, args) {
  const tauri = /** @type {any} */ (globalThis).__TAURI__;
  if (tauri?.core?.invoke) {
    return tauri.core.invoke(cmd, args);
  }
  return null;
}

/** The single entry point every HudEvent source funnels through. */
export function ingest(rawEvent) {
  try {
    view = reduce(view, rawEvent);
  } catch (err) {
    // A malformed frame must not blank the HUD; surface it in the log instead.
    console.error('[thera-hud] bad HudEvent', rawEvent, err);
    return;
  }
  render();
}

/**
 * One Deferred Queue snapshot from the shell (`queue-event` payload:
 * `{"queue": [...]}`). Best-effort: anything that is not an array is ignored.
 */
export function ingestQueue(raw) {
  const goals = raw && Array.isArray(raw.queue)
    ? raw.queue
    : Array.isArray(raw) ? raw : null;
  if (goals === null) return;
  deferredQueue = snapshotQueue(deferredQueue, goals);
  render();
}

/**
 * One chat/audit record from the shell (`chat-event` payload:
 * `{"chat": <record>}`; a bare record is also accepted). Best-effort: a
 * malformed frame is logged and leaves the panel untouched — the HUD never
 * fabricates a record to fill the gap.
 */
export function ingestChat(raw) {
  const payload =
    raw !== null && typeof raw === 'object' && 'chat' in raw ? raw.chat : raw;
  try {
    chat = appendRecord(chat, payload);
  } catch (err) {
    console.error('[thera-hud] bad chat record', raw, err);
    return;
  }
  render();
}

/** Test seam: current view snapshot. */
export function currentView() {
  return view;
}

/** Test seam: current chat record stream. */
export function currentChat() {
  return chat;
}

/** Test seam: current queue snapshot. */
export function currentQueue() {
  return deferredQueue;
}

/** Test seam: reset to the initial state. */
export function reset() {
  view = initialView();
  deferredQueue = emptyQueue();
  chat = initialChat();
  try {
    render();
  } catch {
    // Imported for tests without a DOM: state resets, rendering is skipped.
  }
}

/** Parse `?demo=1` / `?demo=2.5` from the location. */
export function demoConfig(search = location.search) {
  const params = new URLSearchParams(search);
  const raw = params.get('demo');
  if (raw === null) return { enabled: false, speed: 1 };
  const speed = Number.parseFloat(raw);
  return { enabled: true, speed: Number.isFinite(speed) && speed > 0 ? speed : 1 };
}

/**
 * Route one demo event to the right sink (chat record, queue snapshot, or
 * HudEvent).
 * @param {{delayMs: number, queue?: string[], chat?: object}} ev
 */
function demoSink(ev) {
  const { delayMs, ...rest } = ev;
  if (rest.chat) {
    ingestChat(rest);
  } else if (rest.queue) {
    ingestQueue(rest);
  } else {
    ingest(rest);
  }
}

/**
 * Subscribe to the Rust shell's channels via `withGlobalTauri`
 * (window.__TAURI__). Resolves to an unsubscribe fn, or null when not running
 * inside Tauri (e.g. opened as a file:// page).
 */
async function connectTauri() {
  const tauri = /** @type {any} */ (globalThis).__TAURI__;
  if (!tauri?.event?.listen || !tauri?.core?.invoke) {
    return null;
  }
  const unHud = await tauri.event.listen(HUD_EVENT_NAME, (e) => ingest(e.payload));
  const unQ = await tauri.event.listen(QUEUE_EVENT_NAME, (e) => ingestQueue(e.payload));
  const unChat = await tauri.event.listen(CHAT_EVENT_NAME, (e) => ingestChat(e.payload));
  return () => {
    unHud();
    unQ();
    unChat();
  };
}

/** Boot: wire the selected source. */
export async function start() {
  try {
    render();
  } catch (err) {
    // Non-DOM environment (tests): nothing to render, state already initial.
    console.error('[thera-hud] render at boot failed', err);
    return;
  }

  const { enabled, speed } = demoConfig();
  if (enabled) {
    return startDemo(speed);
  }

  const unlisten = await connectTauri();
  if (!unlisten) {
    // The HUD has no state source of its own: its views come entirely from
    // the Desktop Shell. Without the bridge (injection failure in a packaged
    // app, or the page opened outside Tauri) every event would be fabricated
    // — fail loud instead of replaying the demo (reviewer MEDIUM). The demo
    // replay stays available only behind ?demo=.
    console.error(
      '[thera-hud] no Desktop Shell bridge (window.__TAURI__ missing); HUD cannot receive events',
    );
    ingest({ state: 'stopped', detail: 'no Desktop Shell bridge — HUD cannot receive events. Restart Thera.' });
  }
}

function startDemo(speed) {
  const el = dom();
  el.demo.hidden = false;
  el.demo.addEventListener('click', () => replayOnce(speed));
  replayOnce(speed);
}

let cancelReplay = null;

function replayOnce(speed) {
  if (cancelReplay) cancelReplay();
  reset();
  cancelReplay = replayDemo(demoSink, { speed });
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('hud')) {
  start();
}
