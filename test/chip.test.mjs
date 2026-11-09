import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 29: the chip window wiring. The pure view model is covered in
// chip-view.test.mjs; this file drives the real render/toggle/send/status
// paths against a minimal in-DOM simulation. No DOM library, no network, no
// backend: frames are pushed through the same event handler the shell uses.
//
// Each test imports a fresh module instance (cache-busted query) *before* a
// document exists, so the page's real-DOM auto-start guard cannot boot it
// behind the test's back.

class FakeElement {
  constructor() {
    this.id = '';
    this.hidden = false;
    this.value = '';
    this.textContent = '';
    this.dataset = {};
    this.focused = false;
    this._attrs = new Map();
    this._listeners = new Map();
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

  emit(type, event = {}) {
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }

  focus() {
    this.focused = true;
  }
}

class FakeDocument {
  constructor(registry) {
    this._registry = registry;
    this._listeners = new Map();
    this.documentElement = { dataset: {} };
  }

  getElementById(id) {
    return this._registry.get(id) ?? null;
  }

  addEventListener(type, handler) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(handler);
  }

  emit(type, event = {}) {
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }
}

function makeDom() {
  const registry = new Map();
  const ids = [
    'chip-shell',
    'chip',
    'chip-dot',
    'chip-bars',
    'chip-spin',
    'chip-label',
    'mini-composer',
    'composer-state',
    'quick-goal',
    'quick-send',
    'open-console',
    'shortcut-hint',
    'chip-note',
    'shortcut-note',
  ];
  for (const id of ids) registry.set(id, new FakeElement());
  registry.get('mini-composer').hidden = true;
  registry.get('chip-spin').hidden = true;
  registry.get('chip-label').hidden = true;
  registry.get('shortcut-hint').hidden = true;
  registry.get('chip-note').hidden = true;
  registry.get('shortcut-note').hidden = true;
  return { document: new FakeDocument(registry), el: registry };
}

let caseNo = 0;

function makeBridge({ status, statusError = null, invokeError = null } = {}) {
  const calls = [];
  const listeners = new Map();
  const tauri = {
    event: {
      listen: async (channel, handler) => {
        listeners.set(channel, handler);
        return () => listeners.delete(channel);
      },
    },
    core: {
      invoke: async (cmd, args) => {
        calls.push({ cmd, args });
        if (cmd === 'chip_status') {
          if (statusError !== null) throw statusError;
          return (
            status ?? { registered: true, accelerator: 'Ctrl+Space', reason: null }
          );
        }
        if (invokeError !== null) throw invokeError;
        return undefined;
      },
    },
  };
  return { tauri, calls, listeners };
}

async function flush() {
  await new Promise((resolve) => setImmediate(resolve));
}

async function boot({ search = '', bridge = null } = {}) {
  delete globalThis.document;
  const mod = await import(`../src/hud/chip.js?case=${caseNo++}`);
  const { document, el } = makeDom();
  globalThis.document = document;
  globalThis.location = { search };
  globalThis.localStorage = {
    store: new Map(),
    getItem(key) {
      return this.store.has(key) ? this.store.get(key) : null;
    },
    setItem(key, value) {
      this.store.set(key, String(value));
    },
  };
  globalThis.__TAURI__ = bridge?.tauri ?? null;
  await mod.start();
  await flush();
  return { mod, el, doc: document };
}

function cleanup() {
  delete globalThis.document;
  delete globalThis.location;
  delete globalThis.localStorage;
  delete globalThis.__TAURI__;
}

test('with no bridge the chip is idle and says the shell is missing', async () => {
  const { el } = await boot({ search: '' });
  assert.equal(el.get('chip').dataset.state, 'idle');
  assert.equal(el.get('chip-label').hidden, true);
  assert.equal(el.get('chip-bars').hidden, false);
  assert.equal(el.get('shortcut-hint').hidden, true);
  assert.equal(el.get('shortcut-note').hidden, false);
  assert.match(el.get('shortcut-note').textContent, /No Desktop Shell bridge/);
  cleanup();
});

test('demo listening renders the real listening state', async () => {
  const { el } = await boot({ search: '?demo=1&state=listening' });
  assert.equal(el.get('chip').dataset.state, 'listening');
  assert.equal(el.get('chip-bars').hidden, false);
  assert.equal(el.get('chip-spin').hidden, true);
  assert.equal(el.get('chip-label').hidden, false);
  assert.equal(el.get('chip-label').textContent, 'listening');
  assert.equal(el.get('mini-composer').dataset.state, 'listening');
  // Demo never claims an accelerator it did not register.
  assert.equal(el.get('shortcut-hint').hidden, true);
  cleanup();
});

test('demo goal names the real transcript and opens the composer', async () => {
  const { el } = await boot({ search: '?demo=1&state=goal&composer=open' });
  assert.equal(el.get('chip').dataset.state, 'goal');
  assert.equal(el.get('chip-label').textContent, 'summarise the article open in Chrome');
  assert.equal(el.get('chip-spin').hidden, false);
  assert.equal(el.get('mini-composer').hidden, false);
  assert.equal(el.get('composer-state').textContent, 'working');
  assert.equal(el.get('mini-composer').dataset.state, 'goal');
  cleanup();
});

test('executing without a transcript says working, not a goal', async () => {
  const { el } = await boot({ search: '?demo=1&state=executing' });
  assert.equal(el.get('chip').dataset.state, 'executing');
  assert.equal(el.get('chip-label').textContent, 'working');
  cleanup();
});

test('a real bridge registers the accelerator and the hint names it', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  assert.deepEqual(bridge.calls[0], { cmd: 'chip_status', args: {} });
  assert.equal(el.get('shortcut-hint').hidden, false);
  assert.equal(el.get('shortcut-hint').textContent, 'Ctrl+Space');
  assert.equal(el.get('shortcut-note').hidden, true);
  cleanup();
});

test('a refused accelerator names the reason and hides the hint', async () => {
  const bridge = makeBridge({
    status: { registered: false, accelerator: 'Ctrl+Space', reason: 'already in use' },
  });
  const { el } = await boot({ bridge });
  assert.equal(el.get('shortcut-hint').hidden, true);
  assert.equal(el.get('shortcut-note').hidden, false);
  assert.match(el.get('shortcut-note').textContent, /Ctrl\+Space is not available — already in use/);
  cleanup();
});

test('a status query failure is labelled instead of promising a key', async () => {
  const bridge = makeBridge({ statusError: new Error('no shortcut manager') });
  const { el } = await boot({ bridge });
  assert.equal(el.get('shortcut-hint').hidden, true);
  assert.match(el.get('shortcut-note').textContent, /Shortcut state unavailable — no shortcut manager/);
  cleanup();
});

test('clicking the pill asks the shell to grow the window, then opens', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  const resize = bridge.calls.find((call) => call.cmd === 'chip_set_composer');
  assert.deepEqual(resize.args, { open: true });
  assert.equal(el.get('mini-composer').hidden, false);
  assert.equal(el.get('quick-goal').focused, true);
  cleanup();
});

test('a refused resize keeps the composer closed and names the failure', async () => {
  const bridge = makeBridge({ invokeError: new Error('no monitor') });
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  assert.equal(el.get('mini-composer').hidden, true);
  assert.equal(el.get('chip-note').hidden, false);
  assert.match(el.get('chip-note').textContent, /Composer could not open — no monitor/);
  cleanup();
});

test('Enter sends the trimmed goal and clears only after acceptance', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  const input = el.get('quick-goal');
  input.value = '  open the report  ';
  input.emit('keydown', { key: 'Enter', shiftKey: false, preventDefault() {} });
  await flush();
  const send = bridge.calls.find((call) => call.cmd === 'hud_invoke');
  assert.deepEqual(send.args, { goal: 'open the report' });
  assert.equal(input.value, '');
  cleanup();
});

test('a refused send keeps the text and says it was not sent', async () => {
  const bridge = makeBridge({ invokeError: new Error('Agent Backend is not running') });
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  const input = el.get('quick-goal');
  input.value = 'open the report';
  input.emit('keydown', { key: 'Enter', shiftKey: false, preventDefault() {} });
  await flush();
  assert.equal(input.value, 'open the report');
  assert.equal(el.get('chip-note').hidden, false);
  assert.equal(
    el.get('chip-note').textContent,
    'Not sent — Agent Backend is not running',
  );
  cleanup();
});

test('demo send never pretends to send and keeps the typed goal', async () => {
  const { el } = await boot({ search: '?demo=1&state=idle&composer=open' });
  const input = el.get('quick-goal');
  input.value = 'open the report';
  input.emit('keydown', { key: 'Enter', shiftKey: false, preventDefault() {} });
  await flush();
  assert.equal(input.value, 'open the report');
  assert.match(el.get('chip-note').textContent, /Demo — this goal was not sent/);
  cleanup();
});

test('Escape closes the open composer', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  assert.equal(el.get('mini-composer').hidden, false);
  el.get('quick-goal').emit('keydown', { key: 'Escape', preventDefault() {} });
  await flush();
  assert.equal(el.get('mini-composer').hidden, true);
  // Closing also asks the shell to shrink the window back to the pill.
  const resizes = bridge.calls.filter((call) => call.cmd === 'chip_set_composer');
  assert.deepEqual(resizes.at(-1).args, { open: false });
  cleanup();
});

test('a real hud-event moves the chip through states', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  const handler = bridge.listeners.get('hud-event');
  assert.equal(typeof handler, 'function');
  handler({ payload: { state: 'listening' } });
  assert.equal(el.get('chip').dataset.state, 'listening');
  handler({ payload: { state: 'executing', transcript: 'write the summary' } });
  assert.equal(el.get('chip').dataset.state, 'goal');
  assert.equal(el.get('chip-label').textContent, 'write the summary');
  handler({ payload: { state: 'done' } });
  assert.equal(el.get('chip').dataset.state, 'idle');
  assert.equal(el.get('chip-label').hidden, true);
  cleanup();
});

test('Open console calls the real shell command', async () => {
  const bridge = makeBridge();
  const { el } = await boot({ bridge });
  el.get('chip').emit('click');
  await flush();
  el.get('open-console').emit('click');
  await flush();
  assert.ok(bridge.calls.some((call) => call.cmd === 'show_console'));
  cleanup();
});
