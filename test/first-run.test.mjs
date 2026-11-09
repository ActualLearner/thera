import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 28: the First run page wiring. The pure view model is covered in
// first-run-view.test.mjs and the routing gate in first-run-gate.test.mjs;
// this file drives the real render/write/copy/marker paths against a minimal
// in-DOM simulation. Frames arrive through the same event handlers the shell
// uses, so no backend is required.
//
// Each test imports a fresh module instance (cache-busted query) *before* a
// document exists, so the page's real-DOM auto-start guard cannot boot it
// behind the test's back.

class FakeElement {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = '';
    this.textContent = '';
    this.className = '';
    this.href = '';
    this.offsetTop = 0;
    this.scrollTop = 0;
    this.dataset = {};
    this._attrs = new Map();
    this._listeners = new Map();
    this._classes = new Set();
    this.classList = {
      add: (name) => this._classes.add(String(name)),
      remove: (name) => this._classes.delete(String(name)),
      contains: (name) => this._classes.has(String(name)),
    };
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
    if (type === 'click' && event.preventDefault === undefined) {
      event.preventDefault = () => {};
    }
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }
}

class FakeDocument {
  constructor(registry) {
    this._registry = registry;
    this.documentElement = { dataset: {} };
  }

  getElementById(id) {
    return this._registry.get(id) ?? null;
  }
}

function makeDom() {
  const registry = new Map();
  const ids = [
    'theme-toggle',
    'theme-label',
    'marker-note',
    'voice',
    'memory',
    'providers',
    'main',
    'setup-link-voice',
    'setup-link-memory',
    'setup-link-providers',
    'voice-card',
    'voice-toggle',
    'voice-tag',
    'voice-note',
    'memory-path',
    'memory-copy',
    'providers-note',
    'start-console',
    'save-note',
    'shortcut-hint',
    'shortcut-key',
  ];
  for (const id of ids) registry.set(id, new FakeElement());
  for (const leg of ['stt', 'classifier', 'planner']) {
    for (const suffix of ['name', 'env', 'tag', 'detail', 'action']) {
      registry.set(`provider-${leg}-${suffix}`, new FakeElement(suffix === 'action' ? 'a' : 'span'));
    }
  }
  // The page's initial hidden states.
  for (const id of [
    'marker-note',
    'voice-tag',
    'voice-note',
    'providers-note',
    'save-note',
    'shortcut-hint',
  ]) {
    registry.get(id).hidden = true;
  }
  registry.get('voice-toggle').disabled = true;
  registry.get('memory-copy').disabled = true;
  for (const leg of ['stt', 'classifier', 'planner']) {
    registry.get(`provider-${leg}-action`).hidden = true;
    registry.get(`provider-${leg}-detail`).hidden = true;
  }
  const links = ['voice', 'memory', 'providers'];
  links.forEach((id, index) => {
    registry.get(`setup-link-${id}`).setAttribute('href', `#${id}`);
    registry.get(id).id = id;
    registry.get(id).offsetTop = index * 300;
  });
  registry.get('voice').id = 'voice';
  registry.get('memory').id = 'memory';
  registry.get('providers').id = 'providers';
  return { document: new FakeDocument(registry), el: registry };
}

let caseNo = 0;

function makeBridge({
  status,
  marker,
  chipStatus,
  settingsError = null,
  keysError = null,
} = {}) {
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
        if (cmd === 'first_run_status') {
          if (marker === undefined) throw new Error('marker unavailable');
          return marker;
        }
        if (cmd === 'settings_status') {
          if (settingsError !== null) throw settingsError;
          return undefined;
        }
        if (cmd === 'keys_status') {
          if (keysError !== null) throw keysError;
          return undefined;
        }
        if (cmd === 'settings_set') {
          if (settingsError !== null) throw settingsError;
          return undefined;
        }
        if (cmd === 'chip_status') {
          if (chipStatus === undefined) throw new Error('chip status unavailable');
          return chipStatus;
        }
        if (cmd === 'first_run_complete') return status;
        return undefined;
      },
    },
  };
  return { tauri, calls, listeners };
}

async function flush() {
  await new Promise((resolve) => setImmediate(resolve));
}

async function boot({ search = '', bridge = null, clipboard = null } = {}) {
  delete globalThis.document;
  const mod = await import(`../src/hud/first-run.js?case=${caseNo++}`);
  const { document, el } = makeDom();
  globalThis.document = document;
  globalThis.location = { search, href: '' };
  globalThis.localStorage = {
    store: new Map(),
    getItem(key) {
      return this.store.has(key) ? this.store.get(key) : null;
    },
    setItem(key, value) {
      this.store.set(key, String(value));
    },
  };
  Object.defineProperty(globalThis, 'navigator', {
    value: clipboard === null ? {} : { clipboard },
    configurable: true,
    writable: true,
  });
  globalThis.__TAURI__ = bridge?.tauri ?? null;
  await mod.start();
  await flush();
  return { mod, el, doc: document, location: globalThis.location };
}

function cleanup() {
  delete globalThis.document;
  delete globalThis.location;
  delete globalThis.localStorage;
  Object.defineProperty(globalThis, 'navigator', {
    value: undefined,
    configurable: true,
    writable: true,
  });
  delete globalThis.__TAURI__;
}

function settingsFrame(overrides = {}, values = {}) {
  const boot = {
    vision_toggle: false,
    input_modes: 'hold-to-talk',
    vision_needed_popup_toggle: true,
    voice_verbosity: 'smart-on-error',
    prewarm_cdp: false,
    native_x11: false,
    voice_capture: false,
  };
  return {
    settings: {
      path: '/home/you/.thera/settings.json',
      home: '/home/you',
      values: { ...boot, ...values },
      boot_values: { ...boot },
      store: { status: 'ok', reason: null, warnings: [] },
      last_save: null,
      paths: {
        keys: '/home/you/.thera/keys.json',
        episodes: '/home/you/.thera/memory/episodes.db',
      },
      ...overrides,
    },
  };
}

function keysFrame(legOverrides = {}) {
  const base = {
    leg: 'stt',
    provider: 'Deepgram',
    env: 'DEEPGRAM_API_KEY',
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
  };
  return {
    keys: {
      path: '/home/you/.thera/keys.json',
      store: { status: 'ok', reason: null, mode: '0600' },
      legs: [
        { ...base, ...legOverrides.leg0 },
        { ...base, leg: 'classifier', provider: 'Groq', env: 'GROQ_API_KEY', ...legOverrides.leg1 },
        {
          ...base,
          leg: 'planner',
          provider: 'Nebius Token Factory',
          env: 'NEBIUS_API_KEY',
          ...legOverrides.leg2,
        },
      ],
      count: 0,
      stored: 0,
      last_change: null,
    },
  };
}

test('with no bridge setup says it cannot read or write, and offers no fake state', async () => {
  const { el } = await boot({ search: '' });
  assert.match(el.get('voice-note').textContent, /No Desktop Shell bridge/);
  assert.equal(el.get('voice-toggle').disabled, true);
  assert.equal(el.get('memory-copy').disabled, true);
  assert.match(el.get('marker-note').textContent, /No Desktop Shell bridge/);
  cleanup();
});

test('demo renders canned frames, opens no marker, and never claims a save', async () => {
  const bridge = null;
  const { el, location } = await boot({ search: '?demo=1&keys=absent', bridge });
  assert.equal(el.get('voice-toggle').hidden, false);
  assert.equal(el.get('voice-toggle').disabled, false, 'the real frame carries voice_capture');
  assert.equal(el.get('memory-path').textContent, '~/.thera/memory/episodes.db');
  assert.equal(el.get('memory-copy').disabled, false);
  assert.match(el.get('provider-stt-tag').textContent, /absent/);
  assert.equal(el.get('provider-stt-action').hidden, false);
  assert.equal(el.get('provider-stt-action').textContent, 'Connect');
  el.get('start-console').emit('click');
  await flush();
  assert.match(el.get('save-note').textContent, /marker was not written/);
  assert.equal(location.href, '', 'demo does not navigate on a save that did not happen');
  cleanup();
});

test('a real settings frame drives the switch and the boot-only tag', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el } = await boot({ bridge });
  bridge.listeners.get('settings-event')({ payload: settingsFrame({}, { voice_capture: true }) });
  assert.equal(el.get('voice-toggle').checked, true);
  assert.equal(el.get('voice-toggle').disabled, false);
  assert.equal(el.get('voice-tag').hidden, false);
  assert.equal(el.get('voice-tag').textContent, 'applies next launch');
  assert.match(el.get('memory-path').textContent, /^~\/\.thera\/memory\/episodes\.db$/);
  cleanup();
});

test('a rejected voice write reverts to the frame and says Not saved', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
    settingsError: null,
  });
  const { el } = await boot({ bridge });
  bridge.listeners.get('settings-event')({ payload: settingsFrame() });
  // Reject only the write by swapping the command handler for this test.
  const original = bridge.tauri.core.invoke;
  bridge.tauri.core.invoke = async (cmd, args) => {
    if (cmd === 'settings_set') throw new Error('store is read-only');
    return original(cmd, args);
  };
  const toggle = el.get('voice-toggle');
  toggle.checked = true;
  toggle.emit('change');
  await flush();
  assert.equal(toggle.checked, false, 'the last real frame value wins');
  assert.equal(el.get('voice-note').hidden, false);
  assert.match(el.get('voice-note').textContent, /Not saved — store is read-only/);
  cleanup();
});

test('a confirmed voice write keeps applies next launch until the restart', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el } = await boot({ bridge });
  bridge.listeners.get('settings-event')({ payload: settingsFrame() });
  const toggle = el.get('voice-toggle');
  toggle.checked = true;
  toggle.emit('change');
  await flush();
  bridge.listeners.get('settings-event')({ payload: settingsFrame({}, { voice_capture: true }) });
  assert.equal(el.get('voice-toggle').checked, true);
  assert.equal(el.get('voice-tag').textContent, 'applies next launch');
  cleanup();
});

test('provider rows show real leg states and never a dead control', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el } = await boot({ bridge });
  bridge.listeners.get('keys-event')({
    payload: keysFrame({
      leg0: {
        present: true,
        masked: '••••••••7f2a',
        stored: true,
        source: 'key file',
        last_probe: { status: 'ok', at: 1_700_000_000, detail: null },
      },
      leg1: {
        present: true,
        masked: '••••••••c41d',
        stored: true,
        source: 'key file',
        last_probe: { status: 'rejected', at: 1_700_000_000, detail: 'key rejected' },
      },
    }),
  });
  assert.equal(el.get('provider-stt-tag').textContent, 'live');
  assert.equal(el.get('provider-stt-action').textContent, 'Manage in Settings');
  assert.equal(el.get('provider-classifier-tag').textContent, 'rejected');
  assert.match(el.get('provider-classifier-detail').textContent, /key rejected/);
  assert.equal(el.get('provider-planner-tag').textContent, 'absent');
  assert.equal(el.get('provider-planner-action').textContent, 'Connect');
  assert.equal(el.get('provider-planner-action').hidden, false);
  cleanup();
});

test('an unavailable keys frame labels every row instead of inventing absent', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el } = await boot({ bridge });
  bridge.listeners.get('keys-event')({ payload: { keys: { legs: [] } } });
  assert.equal(el.get('providers-note').hidden, false);
  assert.match(el.get('providers-note').textContent, /missing leg/);
  for (const leg of ['stt', 'classifier', 'planner']) {
    assert.equal(el.get(`provider-${leg}-tag`).textContent, 'unavailable');
    assert.equal(el.get(`provider-${leg}-action`).hidden, true);
  }
  cleanup();
});

test('Copy path proves itself: Copied, or a labelled Copy failed', async () => {
  const okBridge = makeBridge({
    marker: { completed: true, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const writes = [];
  const { el } = await boot({
    bridge: okBridge,
    clipboard: { writeText: async (text) => writes.push(text) },
  });
  okBridge.listeners.get('settings-event')({ payload: settingsFrame() });
  el.get('memory-copy').emit('click');
  await flush();
  assert.deepEqual(writes, ['/home/you/.thera/memory/episodes.db']);
  assert.equal(el.get('memory-copy').textContent, 'Copied');
  cleanup();

  const badBridge = makeBridge({
    marker: { completed: true, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const second = await boot({
    bridge: badBridge,
    clipboard: {
      writeText: async () => {
        throw new Error('denied');
      },
    },
  });
  badBridge.listeners.get('settings-event')({ payload: settingsFrame() });
  second.el.get('memory-copy').emit('click');
  await flush();
  assert.equal(second.el.get('memory-copy').textContent, 'Copy failed');
  cleanup();
});

test('a verified marker write navigates to the console', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
    status: { saved: true, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el, location } = await boot({ bridge });
  el.get('start-console').emit('click');
  await flush();
  assert.equal(location.href, 'index.html');
  const call = bridge.calls.find((entry) => entry.cmd === 'first_run_complete');
  assert.ok(call, 'the marker write is the shell command');
  cleanup();
});

test('a failed marker write stays on setup and says Not saved', async () => {
  const bridge = makeBridge({
    marker: { completed: false, path: '/home/you/.thera/first-run.json', reason: null },
    status: { saved: false, path: '/home/you/.thera/first-run.json', reason: 'disk is read-only' },
  });
  const { el, location } = await boot({ bridge });
  el.get('start-console').emit('click');
  await flush();
  assert.equal(location.href, '');
  assert.equal(el.get('save-note').hidden, false);
  assert.equal(el.get('save-note').textContent, 'Not saved — disk is read-only');
  assert.equal(el.get('start-console').disabled, false, 'the user can retry');
  cleanup();
});

test('a completed marker shows the honest re-run line without blocking', async () => {
  const bridge = makeBridge({
    marker: { completed: true, path: '/home/you/.thera/first-run.json', reason: null },
  });
  const { el } = await boot({ bridge });
  assert.equal(el.get('marker-note').hidden, false);
  assert.match(el.get('marker-note').textContent, /completed earlier/);
  cleanup();
});

test('an unreadable marker is labelled, never treated as completed', async () => {
  const bridge = makeBridge({
    marker: {
      completed: false,
      path: '/home/you/.thera/first-run.json',
      reason: 'could not read the first-run marker: permission denied',
    },
  });
  const { el } = await boot({ bridge });
  // The gate fails open to the console; the page, when reached directly, says
  // what the shell actually reported rather than inventing the first boot.
  assert.equal(el.get('marker-note').hidden, false);
  assert.match(el.get('marker-note').textContent, /Setup state unreadable — could not read/);
  cleanup();
});

test('the dock promises Ctrl+Space only when the shell registered it', async () => {
  const marker = { completed: false, path: '/home/you/.thera/first-run.json', reason: null };
  const registered = makeBridge({
    marker,
    chipStatus: { registered: true, accelerator: 'Ctrl+Space', reason: null },
  });
  const first = await boot({ bridge: registered });
  assert.equal(first.el.get('shortcut-hint').hidden, false);
  assert.equal(first.el.get('shortcut-key').textContent, 'Ctrl+Space');
  cleanup();

  const refused = makeBridge({
    marker,
    chipStatus: { registered: false, accelerator: 'Ctrl+Space', reason: 'denied by the platform' },
  });
  const second = await boot({ bridge: refused });
  assert.equal(second.el.get('shortcut-hint').hidden, true, 'a refusal is never a hint');
  cleanup();
});
