/**
 * Thera Console — DOM wiring.
 *
 * Three event sources, one sink:
 *   - real mode: the Rust shell pushes `HudEvent`s over `hud-event`,
 *     Deferred Queue snapshots (relayed from the Agent Backend sidecar) over
 *     `queue-event`, and chat/audit records over `chat-event`.
 *   - demo mode: `?demo=1` (or `?demo=<speed>`) replays the canned script in
 *     demo.js, so the console is verifiable by opening index.html in a browser.
 *
 * All state lives in reduce.js (HUD view), queue.js (Deferred Queue),
 * chat.js (chat/audit records), transcript.js (turn grouping), and input.js
 * (the composer's sendability + copy). This file only turns that state into
 * DOM. It never invents a record, a step, a duration, or a verdict.
 */

import { initialView, reduce } from './reduce.js';
import { emptyQueue, cancelGoal, snapshot as snapshotQueue } from './queue.js';
import { appendRecord, initialChat } from './chat.js';
import { initialInput, reduceInput, canSend, normalizeGoal, composerMode } from './input.js';
import {
  buildTurns,
  turnSteps,
  turnTitle,
  turnOutcome,
  turnVision,
} from './transcript.js';
import { replayDemo } from './demo.js';
import { FIRST_RUN_HREF, firstRunStatus, shouldOpenFirstRun } from './first-run-gate.js';

/** Names emitted from Rust via `app.emit(...)`; see src-tauri/src/ipc.rs. */
export const HUD_EVENT_NAME = 'hud-event';
export const QUEUE_EVENT_NAME = 'queue-event';
export const CHAT_EVENT_NAME = 'chat-event';

/** The head status is the live view state, never a second source of truth. */
const HEAD_STATUS = Object.freeze({
  listening: { label: 'listening', className: 'status attention', pulse: true },
  executing: { label: 'working', className: 'status working', pulse: false },
  trying_again: { label: 'retrying', className: 'status attention', pulse: true },
  stopped: { label: 'stopped', className: 'status', pulse: false },
  done: { label: 'done', className: 'status live', pulse: false },
});

/** The DOM handles, resolved lazily so this module can be imported in a
 * non-browser environment (tests) without throwing. */
function dom() {
  return {
    status: document.getElementById('status'),
    statusDot: document.getElementById('status-dot'),
    statusLabel: document.getElementById('status-label'),
    headDetail: document.getElementById('head-detail'),
    chatScroll: document.getElementById('chat-scroll'),
    chat: document.getElementById('chat'),
    chatEmpty: document.getElementById('chat-empty'),
    chatEmptyNote: document.getElementById('chat-empty-note'),
    queue: document.getElementById('queue'),
    queueCount: document.getElementById('queue-count'),
    queueNote: document.getElementById('queue-note'),
    queueList: document.getElementById('queue-list'),
    queueHint: document.getElementById('queue-hint'),
    composer: document.getElementById('composer'),
    goal: /** @type {HTMLTextAreaElement} */ (document.getElementById('goal-input')),
    send: /** @type {HTMLButtonElement} */ (document.getElementById('goal-send')),
    enterHint: document.getElementById('enter-hint'),
    themeToggle: document.getElementById('theme-toggle'),
    themeLabel: document.getElementById('theme-label'),
  };
}

/** @type {import('./reduce.js').HudView} */
let view = initialView();

/** Whether at least one HudEvent frame has been reduced. Until the first
 * frame the head chip says "starting": it must not pulse a live state the
 * console has not actually seen. */
let sawFrame = false;

/** The Deferred Queue (see queue.js). */
let deferredQueue = emptyQueue();

/** The chat / audit record stream, oldest first (see chat.js). */
let chat = initialChat();

/** The composer's sendability (see input.js). */
let inputRow = initialInput();

/** Demo mode (`?demo`): the canned script runs with no backend behind it, so
 * a submit must stay an honest no-op (see submitGoal). */
let demoMode = false;

/** User expand/collapse choices, by turn id; running turns open by default. */
const expandedTurns = new Map();

/** Follow new turns only while the reader is at the bottom. */
let stickToBottom = true;

/** One-time wiring flags. */
let composerWired = false;
let themeWired = false;
let keysWired = false;
let scrollWired = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function isRunning(v = view) {
  return v.state === 'executing' || v.state === 'trying_again';
}

/** The focus key of the focused control, or null (initial render / nothing
 * focused). render() rebuilds the transcript and queue on every frame, which
 * would otherwise drop keyboard focus on the floor. */
function activeFocusKey() {
  const active = typeof document !== 'undefined' ? document.activeElement : null;
  if (!active || !active.dataset) return null;
  return active.dataset.focusKey ?? null;
}

/** Put focus back on the rebuilt control with this key, else the composer. */
function restoreFocus(key) {
  if (!key || typeof document.querySelector !== 'function') return;
  const next = document.querySelector(`[data-focus-key="${key}"]`);
  const fallback = document.getElementById('goal-input');
  const target = next ?? fallback;
  if (target && typeof target.focus === 'function') target.focus();
}

/** Render the whole view. Cheap enough for a console, and avoids subtle
 * partial-update bugs. The transcript and queue are the only growing lists. */
function render() {
  const el = dom();
  if (!el.chat) return; // imported in a non-DOM environment
  const focusKey = activeFocusKey();

  const head = !sawFrame
    ? { label: 'starting', className: 'status', pulse: false }
    : (HEAD_STATUS[view.state] ?? HEAD_STATUS.listening);
  el.status.className = head.className;
  el.statusDot.className = head.pulse ? 'dot pulse' : 'dot';
  el.statusLabel.textContent = head.label;

  // A degradation must name the missing piece on screen, not only flip the
  // chip: crash and retry reasons are shown beside it while they apply.
  if (el.headDetail) {
    const detail = view.detail;
    const showDetail =
      detail !== null && (view.state === 'stopped' || view.state === 'trying_again');
    el.headDetail.textContent = showDetail ? detail : '';
    el.headDetail.title = showDetail ? detail : '';
    el.headDetail.hidden = !showDetail;
  }

  const turns = buildTurns(chat, view);
  el.chat.replaceChildren(...turns.map(turnNode));
  el.chatEmpty.hidden = turns.length > 0;
  // An empty transcript must not invite typing when the composer is inert:
  // name the missing connection instead of contradicting the disabled box.
  if (el.chatEmptyNote) {
    el.chatEmptyNote.textContent = canSend(inputRow)
      ? 'Type a goal below to start a turn. Voice capture is off until it is connected in Settings.'
      : 'The console is not connected to the Agent Backend, so it cannot start a turn.';
  }

  renderQueue();
  renderComposer();

  if (stickToBottom && Number.isFinite(el.chatScroll.scrollHeight)) {
    el.chatScroll.scrollTop = el.chatScroll.scrollHeight;
  }
  restoreFocus(focusKey);
}

function renderQueue() {
  const el = dom();
  const running = isRunning();
  const mode = composerMode(running);
  const goals = deferredQueue.goals;

  el.queue.hidden = goals.length === 0;
  el.queueCount.textContent = String(goals.length);
  el.queueNote.textContent = mode.queueNote;
  el.queueList.replaceChildren(...goals.map(queueRow));
  // The hint names an action on the first queued goal; with no goal queued
  // there is nothing for Alt+M to promote, so it must not be shown.
  el.queueHint.hidden = !(running && goals.length > 0);
}

function renderComposer() {
  const el = dom();
  const mode = composerMode(isRunning());
  const sendable = canSend(inputRow);

  el.send.textContent = mode.label;
  el.enterHint.textContent = mode.enterHint;
  el.goal.placeholder = mode.placeholder;
  el.goal.disabled = !sendable;
  el.send.disabled = !sendable;
}

/** @param {import('./transcript.js').Turn} turn */
function turnNode(turn) {
  const article = element('article', 'turn');
  article.dataset.turnId = turn.id;

  const prompt = element('div', turn.provisional ? 'prompt live' : 'prompt');
  const chev = element('span', 'chev', '❯');
  chev.setAttribute('aria-hidden', 'true');
  const say = element(
    'span',
    turn.goal === null ? 'say missing' : 'say',
    turn.goal ?? '(goal text unavailable)',
  );
  prompt.append(chev, say);
  article.append(prompt);

  if (turn.provisional) {
    const caret = element('span', 'caret');
    caret.setAttribute('aria-hidden', 'true');
    say.append(caret);
    article.append(element('p', 'partial-note', 'partial · sentence not final'));
    return article;
  }

  const steps = turnSteps(turn);
  if (steps.length > 0 || turn.status === 'running') article.append(runNode(turn, steps));

  const outcome = turnOutcome(turn);
  if (turn.status === 'done') {
    article.append(element('p', 'reply', outcome ?? 'completed'));
  } else if (turn.status === 'stopped') {
    article.append(outcomeNode('stopped', outcome ?? 'Stopped before a verdict was recorded.'));
  } else if (turn.status === 'unknown' && (turn.goal !== null || turn.actions.length > 0)) {
    article.append(outcomeNode('no verdict', 'No verdict was recorded for this turn.'));
  }

  const vision = turnVision(turn);
  if (vision !== null) article.append(element('p', 'run-hint', `Vision · ${vision}`));

  return article;
}

function outcomeNode(tagText, text) {
  const row = element('div', 'outcome');
  row.append(element('span', 'tag stop', tagText), element('span', undefined, text));
  return row;
}

/** @param {import('./transcript.js').Turn} turn */
function runNode(turn, steps) {
  const open = expandedTurns.has(turn.id)
    ? expandedTurns.get(turn.id)
    : turn.status === 'running';

  const run = element('div', 'run');
  run.dataset.open = String(open);

  const top = element('div', 'run-top');
  const toggle = element('button', 'run-toggle');
  toggle.type = 'button';
  toggle.setAttribute('aria-expanded', String(open));
  toggle.dataset.focusKey = 'run:' + turn.id;

  const icon = element('span', turn.status === 'done' ? 'run-icon ok' : 'run-icon');
  icon.setAttribute('aria-hidden', 'true');
  if (turn.status === 'running') {
    icon.append(element('span', 'spinner'));
  } else {
    icon.textContent = turn.status === 'done' ? '✓' : '○';
  }

  const title = element('span', 'run-title', turnTitle(turn));
  const meta = element(
    'span',
    'run-meta',
    turn.at === null ? '' : formatClock(turn.at * 1000),
  );
  const chev = element('span', 'chev', '›');
  chev.setAttribute('aria-hidden', 'true');
  toggle.append(icon, title, meta, chev);
  toggle.addEventListener('click', () => {
    expandedTurns.set(turn.id, !open);
    render();
  });
  top.append(toggle);

  if (turn.status === 'running') {
    const stop = element('button', 'run-stop');
    stop.type = 'button';
    stop.append(element('span', 'sq'), element('span', 'stop-label', 'Stop'));
    stop.addEventListener('click', () => requestInterrupt(stop));
    top.append(stop);
  }

  run.append(top, stepList(steps));
  return run;
}

function stepList(steps) {
  const list = element('ol', 'run-steps');
  for (const step of steps) {
    const row = element('li', `step ${step.state}`);
    const mark = element('span', 'mark');
    mark.setAttribute('aria-hidden', 'true');
    if (step.state === 'done') mark.textContent = '✓';
    else if (step.state === 'failed') mark.textContent = '×';
    else if (step.state === 'unknown') mark.textContent = '?';
    else if (step.state === 'running') mark.append(element('span', 'spinner'));
    row.append(
      mark,
      element('span', 'tool', step.tool),
      element('span', 'args', step.args),
      element('span', 'dur', step.outcome),
    );
    list.append(row);
  }
  return list;
}

/** @param {{id: string, goal: string}} item */
function queueRow(item) {
  const row = element('div', 'queue-item');
  row.dataset.goalId = item.id;

  const remove = element('button', 'q-remove', '×');
  remove.type = 'button';
  remove.dataset.focusKey = 'queue:' + item.id;
  remove.setAttribute('aria-label', `Remove queued goal: ${item.goal}`);
  remove.addEventListener('click', () => onQueueCancel(item.id));

  row.append(element('span', 'q-goal', item.goal), remove);
  return row;
}

/** One queue removal: optimistic local update, then tell the Agent Backend. */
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

/**
 * One composer send: one `hud_invoke` shell call with the trimmed, non-empty
 * goal, or nothing at all. The box clears only after the shell ACCEPTS the
 * send; on rejection the typed goal stays so the user does not retype it.
 */
function submitGoal() {
  const el = dom();
  const goal = normalizeGoal(el.goal.value);
  if (goal === null || !canSend(inputRow)) return;
  if (demoMode) return; // the demo has no backend to accept a goal, so a silent clear would be dishonest
  const box = el.goal;
  invokeShell('hud_invoke', { goal })
    .then(() => {
      box.value = '';
      box.style.height = 'auto';
    })
    .catch((err) => {
      console.error('[thera-hud] hud_invoke failed', err);
    })
    .then(() => refreshSidecarLiveness());
}

/**
 * Ask the backend to interrupt the running turn. The HUD does not stop the
 * turn itself and does not fake a stopped state: the next backend frame is
 * the source of truth. A failed request is logged and the button comes back.
 */
function requestInterrupt(button) {
  if (button) {
    button.disabled = true;
    button.textContent = 'Stopping…';
  }
  invokeShell('hud_interrupt').catch((err) => {
    console.error('[thera-hud] hud_interrupt failed', err);
    render();
  });
}

/**
 * Re-query the shell for sidecar liveness (`sidecar_status`, the same health
 * surface the shell Tray path uses) and fold the answer into the composer.
 * Best-effort (A3): without a bridge it is a no-op; a failed query is logged
 * and changes nothing — it is never treated as a sidecar death.
 */
async function refreshSidecarLiveness() {
  let status;
  try {
    status = await invokeShell('sidecar_status');
  } catch (err) {
    console.error('[thera-hud] sidecar_status failed', err);
    return;
  }
  if (status === null) return;
  inputRow = reduceInput(inputRow, status?.running ? 'sidecar-running' : 'sidecar-down');
  render();
}

function growComposer() {
  const el = dom();
  el.goal.style.height = 'auto';
  const next = Math.min(el.goal.scrollHeight || 24, 132);
  el.goal.style.height = `${next}px`;
}

/** Wire Enter + submit on the composer; no-op without those elements. */
function wireComposer() {
  if (composerWired) return;
  const el = dom();
  if (!el.goal || !el.send) return;
  composerWired = true;

  el.goal.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submitGoal();
    }
  });
  el.goal.addEventListener('input', growComposer);
  el.composer.addEventListener('submit', (event) => {
    event.preventDefault();
    submitGoal();
  });
}

/** Alt+M interrupts the running turn (and the deferred queue then runs the
 * first queued goal). It is inert when nothing is running. */
function wireKeys() {
  if (keysWired || typeof document.addEventListener !== 'function') return;
  keysWired = true;
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) {
      // Console `Esc` hands the screen to the ambient chip. There is no
      // chip to hand to in demo mode or without the shell bridge, so the
      // key stays inert rather than pretending something collapsed.
      if (demoMode) return;
      if (typeof /** @type {any} */ (globalThis).__TAURI__?.core?.invoke !== 'function') return;
      event.preventDefault();
      invokeShell('hud_to_chip').catch((err) => {
        console.error('[thera-hud] hud_to_chip failed', err);
      });
      return;
    }
    if (!event.altKey || String(event.key).toLowerCase() !== 'm') return;
    if (!isRunning()) return;
    event.preventDefault();
    requestInterrupt(null);
  });
}

function wireScroll() {
  if (scrollWired) return;
  const el = dom();
  if (!el.chatScroll) return;
  scrollWired = true;
  el.chatScroll.addEventListener('scroll', () => {
    const s = el.chatScroll;
    stickToBottom = s.scrollHeight - s.scrollTop - s.clientHeight < 48;
    el.chatScroll.className = s.scrollTop > 0 ? 'chat-scroll is-scrolled' : 'chat-scroll';
  });
}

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
    // Storage can be unavailable (private mode, locked-down webview): the
    // theme still applies for this session.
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

/** The single entry point every HudEvent source funnels through. */
export function ingest(rawEvent) {
  const before = view.state;
  try {
    view = reduce(view, rawEvent);
  } catch (err) {
    // A malformed frame must not blank the console; surface it in the log.
    console.error('[thera-hud] bad HudEvent', rawEvent, err);
    return;
  }
  const first = !sawFrame;
  sawFrame = true;
  render();
  // The liveness query is not free and frames are frequent: ask on the first
  // frame and on state changes, not on every frame.
  if (first || before !== view.state) refreshSidecarLiveness();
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
 * malformed frame is logged and leaves the transcript untouched — the HUD
 * never fabricates a record to fill the gap.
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

/** Wall-clock time for a run card; `at` is epoch milliseconds. */
function formatClock(at) {
  return new Date(at).toLocaleTimeString([], {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });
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
  inputRow = initialInput();
  expandedTurns.clear();
  stickToBottom = true;
  sawFrame = false;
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
  wireComposer();
  wireKeys();
  wireScroll();
  wireTheme();

  const { enabled, speed } = demoConfig();
  if (enabled) {
    return startDemo(speed);
  }

  demoMode = false;
  // First run (ticket 28). The marker is Desktop Shell-owned, so the gate is
  // asked once per real boot, before any subscription. Demo and no-bridge
  // never gate: a review harness and a bridgeless page must not reroute. A
  // failed status read fails open to the console — the marker is never
  // fabricated as "completed", and the reason is logged, not swallowed.
  const tauri = /** @type {any} */ (globalThis).__TAURI__;
  if (tauri?.core?.invoke && tauri?.event?.listen) {
    let gate = null;
    try {
      gate = shouldOpenFirstRun(await firstRunStatus());
    } catch (err) {
      console.error('[thera-hud] first-run status unavailable; continuing to the console', err);
    }
    if (gate?.open === true) {
      location.replace(gate.redirect ?? FIRST_RUN_HREF);
      return;
    }
  }
  const unlisten = await connectTauri();
  if (!unlisten) {
    // The console has no state source of its own: its views come entirely
    // from the Desktop Shell. Without the bridge every event would be
    // fabricated — fail loud instead of replaying the demo (reviewer MEDIUM).
    console.error(
      '[thera-hud] no Desktop Shell bridge (window.__TAURI__ missing); HUD cannot receive events',
    );
    ingest({ state: 'stopped', detail: 'no Desktop Shell bridge — HUD cannot receive events. Restart Thera.' });
    return;
  }
  inputRow = reduceInput(inputRow, 'bridge-found');
  await refreshSidecarLiveness();
}

let cancelReplay = null;

function startDemo(speed) {
  if (cancelReplay) cancelReplay();
  reset();
  // Demo mode has no shell bridge and no Agent Backend: the composer must
  // still look ready (a permanently dimmed demo reads as broken), while
  // submitGoal stays the honest no-op.
  demoMode = true;
  inputRow = reduceInput(inputRow, 'bridge-found');
  inputRow = reduceInput(inputRow, 'sidecar-running');
  cancelReplay = replayDemo(demoSink, { speed });
}

// Auto-start only in a real DOM document; importing for tests won't boot it.
if (typeof document !== 'undefined' && document.getElementById('chat')) {
  start();
}
