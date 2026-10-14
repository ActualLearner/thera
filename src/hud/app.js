/**
 * Thera HUD — DOM wiring.
 *
 * Two event sources, one sink:
 *   - real mode: the Rust shell pushes `HudEvent`s over Tauri's event channel.
 *   - demo mode: `?demo=1` (or `?demo=<speed>`) replays the canned script in
 *     demo.js, so the HUD is verifiable by just opening index.html in a browser.
 *
 * All state lives in reduce.js; this file only turns a `HudView` into DOM.
 */

import {
  STATE_PRESENTATION,
  initialView,
  normalizeEvent,
  reduce,
  statusLine,
} from './reduce.js';
import { replayDemo } from './demo.js';

/** Name emitted from Rust via `app.emit("hud-event", …)`. */
export const HUD_EVENT_NAME = 'hud-event';

/**
 * The DOM handles, resolved lazily so this module can be imported in a
 * non-browser environment (tests) without throwing.
 */
function dom() {
  return {
    hud: /** @type {HTMLElement} */ (document.getElementById('hud')),
    status: document.getElementById('status'),
    transcript: document.getElementById('transcript'),
    log: document.getElementById('log'),
    logEmpty: document.getElementById('log-empty'),
    queue: document.getElementById('queue'),
    queueEmpty: document.getElementById('queue-empty'),
    demo: /** @type {HTMLButtonElement} */ (document.getElementById('demo-toggle')),
  };
}

/** @type {import('./reduce.js').HudView} */
let view = initialView();

/**
 * Render the whole view — cheap enough for a tray HUD, and avoids subtle
 * partial-update bugs. The log is the only growing list.
 * @param {import('./reduce.js').HudView} v
 */
export function render(v) {
  const el = dom();
  const pres = STATE_PRESENTATION[v.state];
  el.hud.dataset.state = v.state;
  el.hud.dataset.tone = pres.tone;
  el.status.textContent = statusLine(v);

  if (v.transcript) {
    el.transcript.textContent = v.transcript;
    el.transcript.hidden = false;
  } else {
    el.transcript.hidden = true;
  }

  el.log.replaceChildren(...v.log.map(logRow));
  el.logEmpty.hidden = v.log.length > 0;

  el.queue.replaceChildren(...v.deferred.map(queueRow));
  el.queueEmpty.hidden = v.deferred.length > 0;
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

/** @param {import('./reduce.js').DeferredItem} item */
function queueRow(item) {
  const li = document.createElement('li');
  li.textContent = item.goal;
  return li;
}

/** Local-time HH:MM:SS for the log gutter. */
function formatClock(ms) {
  const d = new Date(ms);
  const p = (n) => String(n).padStart(2, '0');
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
}

/**
 * The single entry point every source funnels through.
 * @param {unknown} rawEvent
 */
export function ingest(rawEvent) {
  try {
    view = reduce(view, rawEvent);
  } catch (err) {
    // A malformed frame must not blank the HUD; surface it in the log instead.
    console.error('[thera-hud] bad HudEvent', rawEvent, err);
    return;
  }
  render(view);
}

/** Test seam: current view snapshot. */
export function currentView() {
  return view;
}

/** Test seam: reset to the initial view. */
export function reset() {
  view = initialView();
  render(view);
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
 * Subscribe to the Rust shell's event channel. Resolves to an unsubscribe fn,
 * or null when not running inside Tauri (e.g. opened as a file:// page).
 */
async function connectTauri() {
  // Imported dynamically so a plain browser never tries to load the IPC code.
  let listen;
  try {
    ({ listen } = await import('@tauri-apps/api/event'));
  } catch {
    return null;
  }
  if (typeof listen !== 'function') return null;
  return listen(HUD_EVENT_NAME, (e) => ingest(e.payload));
}

/** Boot: wire the selected source. */
export async function start() {
  const el = dom();
  render(view);

  const { enabled, speed } = demoConfig();
  if (enabled) {
    el.demo.hidden = false;
    el.demo.addEventListener('click', () => replayOnce(speed));
    replayOnce(speed);
    return;
  }

  const unlisten = await connectTauri();
  if (!unlisten) {
    // Not in Tauri and no demo flag: fall back to the demo so the page is never
    // a blank window. This is a dev convenience, not production behaviour.
    console.info('[thera-hud] no Tauri event bridge; falling back to demo replay');
    el.demo.hidden = false;
    el.demo.addEventListener('click', () => replayOnce(speed));
    replayOnce(speed);
  }
}
let cancelReplay = null;

function replayOnce(speed) {
  if (cancelReplay) cancelReplay();
  reset();
  cancelReplay = replayDemo((ev) => {
    const { delayMs, ...raw } = ev;
    ingest(raw);
  }, { speed });
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('hud')) {
  start();
}
