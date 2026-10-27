import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 21: the HUD typed-goal input row, wired in app.js. No DOM library:
// a minimal in-DOM simulation (document + element shims) exercises the real
// app.js boot/render/send paths the way the page runs under Tauri.
const app = await import('../src/hud/app.js');
const { resetVisionUi } = await import('../src/hud/vision.js');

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

  querySelector() {
    // FakeElement has no tree walker: vision.js's fallback path is fine here.
    return null;
  }
}

/** The exact element set app.js's `dom()` resolves, plus the input row. */
function makeDom() {
  const registry = new Map();
  const elementFor = (id) => {
    const tag =
      id === 'goal-input' ? 'input' : id === 'goal-send' || id === 'demo-toggle' ? 'button' : 'div';
    registry.set(id, new FakeElement(tag));
  };
  for (const id of [
    'hud',
    'status',
    'transcript',
    'log',
    'log-empty',
    'chat',
    'chat-empty',
    'queue',
    'queue-empty',
    'demo-toggle',
    'goal-input',
    'goal-send',
  ]) {
    elementFor(id);
  }
  return {
    document: {
      getElementById: (id) => registry.get(id) ?? null,
      createElement: (tag) => new FakeElement(tag),
    },
    elements: registry,
  };
}

// --------------------------------------------------------------------------
// Test environment (one document shared by every test: app.js holds module
// state on purpose; each test boots the real path and reset()s between).
// --------------------------------------------------------------------------

const dom = makeDom();
globalThis.document = dom.document;
globalThis.location = { search: '' };

const invokeCalls = [];
let sidecarRunning = true;
let hudInvokeError = null;
let statusQueryError = null;

function setTauriBridge(present) {
  globalThis.__TAURI__ = present
    ? {
        event: {
          listen: async (_channel, _handler) => () => {},
        },
        core: {
          invoke: async (cmd, args) => {
            if (cmd === 'sidecar_status') {
              if (statusQueryError !== null) throw statusQueryError;
              return { running: sidecarRunning, pid: 1234, restarts: 0, last_error: null };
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
  resetVisionUi();
  invokeCalls.length = 0;
  sidecarRunning = true;
  hudInvokeError = null;
  statusQueryError = null;
  setTauriBridge(true);
  dom.elements.get('hud').children = [];
  goalInput().value = '';
  goalInput().disabled = false;
  goalSend().disabled = false;
});

test.afterEach(() => {
  globalThis.__TAURI__ = null;
});

test('without a shell bridge the input row is present but inert', async () => {
  setTauriBridge(false);
  await boot();

  assert.equal(goalInput().disabled, true, 'input must be disabled without __TAURI__');
  assert.equal(goalSend().disabled, true, 'send button must be disabled without __TAURI__');

  // Even a direct send attempt is a no-op: no command, no fabricated frames.
  goalInput().value = 'buy milk';
  goalInput().emit('keydown', { key: 'Enter' });
  await flush();
  assert.deepEqual(invokeCalls, []);
  assert.equal(goalInput().value, 'buy milk', 'a blocked send must not clear the box');
});

test('a bridge with a dead sidecar keeps the row inert', async () => {
  sidecarRunning = false;
  await boot();

  assert.equal(goalInput().disabled, true);
  assert.equal(goalSend().disabled, true);

  goalInput().value = 'open the window';
  goalInput().emit('keydown', { key: 'Enter' });
  await flush();
  assert.deepEqual(invokeCalls, []);
});

test('bridge + live sidecar: Enter sends the trimmed goal to hud_invoke and clears the box', async () => {
  await boot();

  assert.equal(goalInput().disabled, false, 'input must be enabled while the sidecar is live');
  assert.equal(goalSend().disabled, false, 'send button must be enabled while the sidecar is live');

  goalInput().value = '  open Spotify  ';
  goalInput().emit('keydown', { key: 'Enter' });
  await flush();

  assert.equal(invokeCalls.length, 1, 'one Enter is exactly one shell command');
  assert.equal(invokeCalls[0].cmd, 'hud_invoke');
  assert.deepEqual(invokeCalls[0].args, { goal: 'open Spotify' }, 'the goal is trimmed once, in the HUD');
  assert.equal(goalInput().value, '', 'the box is cleared on send');
});

test('the send button sends; Enter and click are equivalent', async () => {
  await boot();

  goalInput().value = 'resize the window';
  goalSend().emit('click', {});
  await flush();

  assert.equal(invokeCalls.length, 1);
  assert.equal(invokeCalls[0].cmd, 'hud_invoke');
  assert.deepEqual(invokeCalls[0].args, { goal: 'resize the window' });
  assert.equal(goalInput().value, '');
});

test('whitespace-only input sends nothing and leaves the box untouched', async () => {
  await boot();

  // Positive control: a non-blank goal does go out, so the "send count did
  // not increase" assertions below pin non-sending rather than a broken test.
  goalInput().value = 'open Spotify';
  goalInput().emit('keydown', { key: 'Enter' });
  await flush();
  assert.equal(invokeCalls.length, 1, 'control: one real goal is one shell command');

  goalInput().value = '   ';
  goalInput().emit('keydown', { key: 'Enter' });
  goalSend().emit('click', {});
  await flush();

  assert.deepEqual(invokeCalls, [{ cmd: 'hud_invoke', args: { goal: 'open Spotify' } }],
    'whitespace sent nothing: still exactly the one control send');
  assert.equal(goalInput().value, '   ', 'the box is not cleared when nothing was sent');
});

test('a failed send over a sidecar that died mid-flight fails honestly and re-disables the row', async () => {
  await boot();
  hudInvokeError = new Error('Agent Backend is not running: goal not sent');
  sidecarRunning = false; // what a fresh sidecar_status query will now report

  const errors = [];
  const realError = console.error;
  console.error = (...args) => errors.push(args.join(' '));
  try {
    goalInput().value = 'play the radio';
    goalInput().emit('keydown', { key: 'Enter' });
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
    // The next HUD frame refreshes liveness; the query itself fails this time
    // (transport error, not a sidecar death).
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
    'an unavailable status answer must not flip the row to dead',
  );
});
