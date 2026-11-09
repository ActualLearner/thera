import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 24: the console surface wired in app.js. No DOM library: a minimal
// in-DOM simulation exercises the real boot/render/send/interrupt paths the
// way the page runs under Tauri.
const app = await import('../src/hud/app.js');

// --------------------------------------------------------------------------
// Minimal DOM simulation — only the surface app.js uses.
// --------------------------------------------------------------------------

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.children = [];
    this.hidden = false;
    this.disabled = false;
    this.className = '';
    this.value = '';
    this.placeholder = '';
    this.type = '';
    this.style = {};
    this.scrollTop = 0;
    this.scrollHeight = 24;
    this.clientHeight = 0;
    this.dataset = new Proxy(
      {},
      {
        set: (target, key, next) => {
          target[key] = String(next);
          return true;
        },
        get: (target, key) => target[key],
        deleteProperty: (target, key) => {
          delete target[key];
          return true;
        },
      },
    );
    this._attrs = new Map();
    this._listeners = new Map();
  }

  get textContent() {
    return this.children
      .map((child) => (typeof child === 'string' ? child : child.textContent))
      .join('');
  }

  set textContent(next) {
    this.children = [String(next)];
  }

  append(...nodes) {
    for (const node of nodes) {
      this.children.push(node);
      if (typeof node === 'object') node.parentElement = this;
    }
  }

  prepend(node) {
    this.children.unshift(node);
    if (typeof node === 'object') node.parentElement = this;
  }

  replaceChildren(...nodes) {
    this.children = [];
    this.append(...nodes);
  }

  setAttribute(name, value) {
    this._attrs.set(name, String(value));
  }

  getAttribute(name) {
    return this._attrs.get(name) ?? null;
  }

  addEventListener(type, handler) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(handler);
  }

  emit(type, event) {
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }

  focus() {
    if (this.ownerDocument) this.ownerDocument.activeElement = this;
  }
}

class FakeDocument {
  constructor(registry) {
    this._registry = registry;
    this.documentElement = { dataset: {} };
    this.activeElement = null;
    this._listeners = new Map();
  }

  getElementById(id) {
    return this._registry.get(id) ?? null;
  }

  createElement(tag) {
    const node = new FakeElement(tag);
    node.ownerDocument = this;
    return node;
  }

  /** Only what restoreFocus needs: a lookup by `data-focus-key`. */
  querySelector(selector) {
    const match = /^\[data-focus-key="(.*)"\]$/.exec(selector);
    if (match === null) return null;
    const key = match[1];
    for (const node of this._registry.values()) {
      const found = walk(node).find((n) => n.dataset && n.dataset.focusKey === key);
      if (found) return found;
    }
    return null;
  }

  addEventListener(type, handler) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(handler);
  }

  emit(type, event) {
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }
}

/** The exact element set app.js's `dom()` resolves. */
function makeDom() {
  const registry = new Map();
  const ids = [
    'status',
    'status-dot',
    'status-label',
    'head-detail',
    'chat-scroll',
    'chat',
    'chat-empty',
    'chat-empty-note',
    'queue',
    'queue-count',
    'queue-note',
    'queue-list',
    'queue-hint',
    'composer',
    'goal-input',
    'goal-send',
    'enter-hint',
    'theme-toggle',
    'theme-label',
  ];
  for (const id of ids) {
    const tag =
      id === 'goal-input'
        ? 'textarea'
        : id === 'goal-send' || id === 'theme-toggle'
          ? 'button'
          : 'div';
    registry.set(id, new FakeElement(tag));
  }
  const chatScroll = registry.get('chat-scroll');
  chatScroll.scrollHeight = 1000;
  chatScroll.clientHeight = 600;
  const document = new FakeDocument(registry);
  for (const node of registry.values()) node.ownerDocument = document;
  return {
    document,
    elements: registry,
  };
}

function walk(node, out = []) {
  if (node === null || typeof node !== 'object') return out;
  out.push(node);
  for (const child of node.children) walk(child, out);
  return out;
}

function byClass(root, cls) {
  return walk(root).find(
    (node) =>
      typeof node.className === 'string' &&
      node.className.split(/\s+/).includes(cls),
  );
}

function countClass(root, cls) {
  return walk(root).filter(
    (node) =>
      typeof node.className === 'string' &&
      node.className.split(/\s+/).includes(cls),
  ).length;
}

// --------------------------------------------------------------------------
// Test environment (one document shared by every test: app.js holds module
// state on purpose; each test boots the real path and reset()s between).
// --------------------------------------------------------------------------

const dom = makeDom();
globalThis.document = dom.document;
globalThis.location = {
  search: '',
  replaced: [],
  replace(url) {
    this.replaced.push(String(url));
  },
};
globalThis.localStorage = {
  store: new Map(),
  getItem(key) {
    return this.store.has(key) ? this.store.get(key) : null;
  },
  setItem(key, value) {
    this.store.set(key, String(value));
  },
};

const invokeCalls = [];
let sidecarRunning = true;
let hudInvokeError = null;
let statusQueryError = null;
// Ticket 28: the first-run gate is exercised through the same bridge.
let firstRunAnswer = undefined;
let firstRunError = null;
const listenChannels = [];

function setTauriBridge(present) {
  globalThis.__TAURI__ = present
    ? {
        event: {
          listen: async (channel, _handler) => {
            listenChannels.push(channel);
            return () => {};
          },
        },
        core: {
          invoke: async (cmd, args) => {
            if (cmd === 'sidecar_status') {
              if (statusQueryError !== null) throw statusQueryError;
              return { running: sidecarRunning, pid: 1234, restarts: 0, last_error: null };
            }
            if (cmd === 'first_run_status') {
              if (firstRunError !== null) throw firstRunError;
              return firstRunAnswer;
            }
            invokeCalls.push({ cmd, args });
            if (hudInvokeError !== null) throw hudInvokeError;
            return undefined;
          },
        },
      }
    : null;
}

const goalInput = () => dom.elements.get('goal-input');
const goalSend = () => dom.elements.get('goal-send');
const queue = () => dom.elements.get('queue');
const chat = () => dom.elements.get('chat');

async function flush() {
  // setImmediate runs after every pending microtask (liveness refresh etc.),
  // so asserts observe the settled state without a single real sleep.
  await new Promise((resolve) => setImmediate(resolve));
}

async function boot() {
  await app.start();
  await flush();
}

test.beforeEach(async () => {
  app.reset();
  invokeCalls.length = 0;
  listenChannels.length = 0;
  globalThis.location.replaced.length = 0;
  sidecarRunning = true;
  hudInvokeError = null;
  statusQueryError = null;
  firstRunAnswer = undefined;
  firstRunError = null;
  setTauriBridge(true);
  dom.document.documentElement.dataset.theme = 'dark';
  dom.document.activeElement = null;
  globalThis.localStorage.store.clear();
  chat().children = [];
  queue().hidden = true;
  dom.elements.get('queue-list').children = [];
  dom.elements.get('queue-hint').hidden = true;
  goalInput().value = '';
  goalInput().disabled = false;
  goalSend().disabled = false;
  dom.elements.get('theme-label').textContent = 'Light';
});

test.afterEach(() => {
  globalThis.__TAURI__ = null;
});

test('without a shell bridge the composer is present but inert', async () => {
  setTauriBridge(false);
  await boot();

  assert.equal(goalInput().disabled, true, 'composer must be disabled without __TAURI__');
  assert.equal(goalSend().disabled, true, 'send button must be disabled without __TAURI__');
  assert.equal(dom.elements.get('chat-empty').hidden, false, 'empty transcript is labelled');
  assert.match(
    dom.elements.get('chat-empty-note').textContent,
    /not connected to the Agent Backend/,
    'an inert composer must not invite typing',
  );

  // Even a direct send attempt is a no-op: no command, no fabricated frames.
  goalInput().value = 'buy milk';
  goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
  await flush();
  assert.deepEqual(invokeCalls, []);
  assert.equal(goalInput().value, 'buy milk', 'a blocked send must not clear the box');
});

test('a missing first-run marker reroutes to the first-run page before subscribing', async () => {
  // Ticket 28: the gate lives in app.start() for real mode only. The
  // uncompleted marker is the honest "first boot" case: redirect instead of
  // subscribing, so no console frame is consumed behind setup.
  firstRunAnswer = { completed: false, path: '/home/you/.thera/first-run.json', reason: null };
  await boot();
  assert.deepEqual(globalThis.location.replaced, ['./first-run.html']);
  assert.deepEqual(listenChannels, [], 'the console is not subscribed while setup is pending');
  assert.deepEqual(invokeCalls, [], 'no sidecar query either: the page is left');
});

test('a completed first-run marker keeps the console on the console', async () => {
  firstRunAnswer = { completed: true, path: '/home/you/.thera/first-run.json', reason: null };
  await boot();
  assert.deepEqual(globalThis.location.replaced, [], 'second run is not sent back to setup');
  assert.equal(listenChannels.length, 3, 'the console subscribes normally');
});

test('a failed first-run status fails open to the console', async () => {
  // A broken marker read must never trap the user inside setup, and must
  // never be fabricated into "completed": the console proceeds and logs.
  firstRunError = new Error('no Desktop Shell bridge');
  await boot();
  assert.deepEqual(globalThis.location.replaced, []);
  assert.equal(listenChannels.length, 3, 'the console continues normally');
});

test('a bridge with a dead sidecar keeps the composer inert', async () => {
  sidecarRunning = false;
  await boot();

  assert.equal(goalInput().disabled, true);
  assert.equal(goalSend().disabled, true);

  goalInput().value = 'open the window';
  goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
  await flush();
  assert.deepEqual(invokeCalls, []);
});

test('bridge + live sidecar: Enter sends the trimmed goal to hud_invoke and clears the box', async () => {
  await boot();

  assert.equal(goalInput().disabled, false, 'composer must be enabled while the sidecar is live');
  assert.equal(goalSend().disabled, false);

  goalInput().value = '  open Spotify  ';
  goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
  await flush();

  assert.equal(invokeCalls.length, 1, 'one Enter is exactly one shell command');
  assert.equal(invokeCalls[0].cmd, 'hud_invoke');
  assert.deepEqual(invokeCalls[0].args, { goal: 'open Spotify' }, 'the goal is trimmed once, in the HUD');
  assert.equal(goalInput().value, '', 'the box is cleared on send');
});

test('the primary button sends; Enter and click are equivalent', async () => {
  await boot();

  goalInput().value = 'resize the window';
  dom.elements.get('composer').emit('submit', { preventDefault() {} });
  await flush();

  assert.equal(invokeCalls.length, 1);
  assert.equal(invokeCalls[0].cmd, 'hud_invoke');
  assert.deepEqual(invokeCalls[0].args, { goal: 'resize the window' });
  assert.equal(goalInput().value, '');
});

test('whitespace-only input sends nothing and leaves the box untouched', async () => {
  await boot();

  goalInput().value = 'open Spotify';
  goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
  await flush();
  assert.equal(invokeCalls.length, 1, 'control: one real goal is one shell command');

  goalInput().value = '   ';
  goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
  dom.elements.get('composer').emit('submit', { preventDefault() {} });
  await flush();

  assert.deepEqual(invokeCalls, [{ cmd: 'hud_invoke', args: { goal: 'open Spotify' } }],
    'whitespace sent nothing: still exactly the one control send');
  assert.equal(goalInput().value, '   ', 'the box is not cleared when nothing was sent');
});

test('a failed send over a sidecar that died mid-flight fails honestly and re-disables the composer', async () => {
  await boot();
  hudInvokeError = new Error('Agent Backend is not running: goal not sent');
  sidecarRunning = false; // what a fresh sidecar_status query will now report

  const errors = [];
  const realError = console.error;
  console.error = (...args) => errors.push(args.join(' '));
  try {
    goalInput().value = 'play the radio';
    goalInput().emit('keydown', { key: 'Enter', preventDefault() {} });
    await flush();
  } finally {
    console.error = realError;
  }

  assert.equal(invokeCalls.length, 1, 'the shell was still asked; the shell decides liveness');
  assert.equal(goalInput().value, 'play the radio', 'a failed send keeps the typed goal — the user must not retype it');
  assert.equal(errors.length, 1, 'the failure is logged, never swallowed');
  assert.match(errors[0], /hud_invoke failed/);
  assert.equal(goalInput().disabled, true, 'a failed send means the sidecar is not live: disable');
});

test('a failed liveness query degrades; it is never treated as a sidecar death', async () => {
  await boot();
  assert.equal(goalInput().disabled, false);

  const errors = [];
  const realError = console.error;
  console.error = (...args) => errors.push(args.join(' '));
  try {
    statusQueryError = new Error('sidecar_status failed');
    app.ingest({ state: 'listening' });
    await flush();
  } finally {
    console.error = realError;
  }

  assert.equal(errors.length, 1, 'the failed query is logged, never silent');
  assert.match(errors[0], /sidecar_status failed/);
  assert.equal(
    goalInput().disabled,
    false,
    'an unavailable status answer must not flip the composer to dead',
  );
});

test('a stopped frame names the degradation in the head; listening hides it again', async () => {
  await boot();
  app.ingest({ state: 'stopped', detail: 'Agent Backend keeps crashing — giving up. Check logs.' });
  await flush();

  const headDetail = dom.elements.get('head-detail');
  assert.equal(headDetail.hidden, false, 'the degradation is named on screen, not only in the chip');
  assert.equal(
    headDetail.textContent,
    'Agent Backend keeps crashing — giving up. Check logs.',
  );

  app.ingest({ state: 'listening' });
  await flush();
  assert.equal(headDetail.hidden, true, 'the detail line is hidden once the state recovers');
});

test('clicking × removes the queued goal and tells the backend', async () => {
  await boot();
  app.ingestQueue({ queue: [{ id: 'g1', goal: 'mute notifications' }, { id: 'g2', goal: 'open Gmail' }] });
  await flush();
  const remove = byClass(dom.elements.get('queue-list'), 'q-remove');
  assert.ok(remove, 'a queued row has a remove control');
  remove.emit('click', {});
  await flush();
  assert.deepEqual(app.currentQueue().goals.map((g) => g.id), ['g2']);
  assert.ok(invokeCalls.some((c) => c.cmd === 'cancel_goal' && c.args.goalId === 'g1'));
});

test('a rejected cancel is logged and the next snapshot is the truth', async () => {
  await boot();
  app.ingestQueue({ queue: [{ id: 'g1', goal: 'mute notifications' }] });
  await flush();
  hudInvokeError = new Error('Agent Backend is not running');
  const errors = [];
  const realError = console.error;
  console.error = (...a) => errors.push(a.join(' '));
  try {
    byClass(dom.elements.get('queue-list'), 'q-remove').emit('click', {});
    await flush();
  } finally {
    console.error = realError;
  }
  assert.match(errors[0], /cancel_goal failed/);
  assert.deepEqual(app.currentQueue().goals, [], 'optimistic removal stands until the backend speaks');
  app.ingestQueue({ queue: [{ id: 'g1', goal: 'mute notifications' }] });
  await flush();
  assert.deepEqual(app.currentQueue().goals.map((g) => g.id), ['g1'], 'a later snapshot restores the truth');
});

test('Stop is reachable the moment a turn starts, before any plan exists', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'open Firefox' });
  app.ingest({ state: 'executing' });
  await flush();

  const run = byClass(chat(), 'run');
  assert.ok(run, 'a running turn renders a run card with no plan yet');
  const stop = byClass(run, 'run-stop');
  assert.ok(stop, 'the run card carries a Stop button from the first frame');
  assert.equal(stop.textContent, 'Stop');
});

test('keyboard focus survives a re-render on the same run toggle', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'summarise the article' });
  app.ingestChat({
    id: 'p1',
    timestamp: 1.1,
    kind: 'plan',
    rationale: 'read it',
    confidence: 0.8,
    steps: [{ tool: 'memory_search', args: { query: 'article' } }],
  });
  app.ingest({ state: 'executing', step_index: 1, step_total: 1 });
  await flush();

  const toggle = byClass(chat(), 'run-toggle');
  assert.ok(toggle, 'a running turn renders a run toggle');
  dom.document.activeElement = toggle;

  // One more record forces a full re-render (the transcript is rebuilt).
  app.ingestChat({
    id: 'a1',
    timestamp: 1.2,
    kind: 'action',
    step_index: 1,
    step_total: 1,
    step: { tool: 'memory_search', args: { query: 'article' } },
    ok: true,
    exit_code: 0,
    stdout: '',
    stderr: '',
    reason: null,
  });
  await flush();

  const next = byClass(chat(), 'run-toggle');
  assert.notEqual(next, toggle, 'the re-render rebuilt the run card');
  assert.equal(next.dataset.focusKey, toggle.dataset.focusKey, 'the focus key is stable');
  assert.equal(dom.document.activeElement, next, 'focus moved to the new node, not the detached one');
});

test('chat records render as one turn with a run card and the verdict', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'open Firefox' });
  app.ingestChat({
    id: 'p1',
    timestamp: 1.1,
    kind: 'plan',
    rationale: 'open it',
    confidence: 0.9,
    steps: [{ tool: 'xdg-open', args: { target: 'firefox' } }],
  });
  app.ingestChat({
    id: 'a1',
    timestamp: 1.2,
    kind: 'action',
    step_index: 1,
    step_total: 1,
    step: { tool: 'xdg-open', args: { target: 'firefox' } },
    ok: true,
    exit_code: 0,
    stdout: '',
    stderr: '',
    reason: null,
  });
  app.ingestChat({ id: 'v1', timestamp: 2, kind: 'verdict', succeeded: true, detail: 'Firefox is open.' });
  await flush();

  assert.equal(countClass(chat(), 'turn'), 1, 'one committed goal is one turn');
  assert.match(chat().textContent, /open Firefox/);
  assert.match(chat().textContent, /Ran 1 step/);
  assert.match(chat().textContent, /Firefox is open\./);
  assert.match(chat().textContent, /xdg-open/);
  assert.match(chat().textContent, /ok/);
  assert.doesNotMatch(chat().textContent, /\d+ms|\d+\.\d+s/, 'the wire record has no duration: never invent one');
  assert.equal(dom.elements.get('chat-empty').hidden, true);
});

test('a running turn opens its card, switches the composer to Queue, and Alt+M interrupts', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'summarise the article' });
  app.ingestChat({
    id: 'p1',
    timestamp: 1.1,
    kind: 'plan',
    rationale: 'read it',
    confidence: 0.8,
    steps: [
      { tool: 'memory_search', args: { query: 'article' } },
      { tool: 'screenshot', args: {} },
    ],
  });
  app.ingestQueue({ queue: [{ id: 'g1', goal: 'mute the notifications' }] });
  app.ingest({ state: 'executing', step_index: 1, step_total: 2 });
  await flush();

  assert.equal(goalSend().textContent, 'Queue', 'a running turn queues, so the button says Queue');
  assert.equal(dom.elements.get('enter-hint').textContent, 'to queue');
  assert.equal(goalInput().placeholder, 'Queue a goal for after this turn…');
  assert.equal(queue().hidden, false);
  assert.equal(dom.elements.get('queue-count').textContent, '1');
  assert.equal(dom.elements.get('queue-note').textContent, 'runs after this turn');
  assert.equal(dom.elements.get('queue-hint').hidden, false, 'the interrupt contract is visible');
  assert.equal(byClass(chat(), 'run').dataset.open, 'true', 'the live run is expanded');
  assert.equal(countClass(chat(), 'step'), 2, 'executed + pending plan steps are both shown');
  assert.equal(countClass(chat(), 'running'), 1);

  dom.document.emit('keydown', { altKey: true, key: 'm', preventDefault() {} });
  await flush();
  assert.equal(invokeCalls.length, 1);
  assert.equal(invokeCalls[0].cmd, 'hud_interrupt');
});

test('Alt+M is inert when no turn is running', async () => {
  await boot();
  dom.document.emit('keydown', { altKey: true, key: 'm', preventDefault() {} });
  await flush();
  assert.deepEqual(invokeCalls, []);
});

test('an idle console offers Send and hides the interrupt hint', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'open Firefox' });
  app.ingestChat({ id: 'v1', timestamp: 2, kind: 'verdict', succeeded: true, detail: 'done' });
  app.ingest({ state: 'done' });
  await flush();

  assert.equal(goalSend().textContent, 'Send');
  assert.equal(dom.elements.get('enter-hint').textContent, 'to send');
  assert.equal(goalInput().placeholder, 'Type a goal…');
  assert.equal(dom.elements.get('queue-hint').hidden, true);
});

test('a stopped turn without a verdict is labelled, not guessed', async () => {
  await boot();
  app.ingestChat({ id: 't1', timestamp: 1, kind: 'transcript', text: 'email Sara' });
  app.ingest({ state: 'stopped' });
  await flush();

  assert.match(chat().textContent, /stopped/i);
  assert.match(chat().textContent, /before a verdict was recorded/i);
  assert.doesNotMatch(chat().textContent, /completed/i);
});

test('the theme toggle applies and persists the choice', async () => {
  await boot();
  assert.equal(dom.document.documentElement.dataset.theme, 'dark');
  assert.equal(dom.elements.get('theme-label').textContent, 'Light');

  dom.elements.get('theme-toggle').emit('click', {});
  assert.equal(dom.document.documentElement.dataset.theme, 'light');
  assert.equal(dom.elements.get('theme-label').textContent, 'Dark');
  assert.equal(globalThis.localStorage.getItem('thera-theme'), 'light');
});
