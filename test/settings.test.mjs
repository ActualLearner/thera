import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 26: the Settings page wiring. The pure view model is covered in
// settings-view.test.mjs; this file drives the real render/command/dialog/copy
// paths against a minimal in-DOM simulation. No DOM library, no network, no
// backend: frames are pushed through the same event handler the shell uses.
//
// Each test imports a fresh module instance (cache-busted query) so the
// module's wiring flags and page-local transients start clean, and installs
// its own fake document. The module is imported *before* the document exists
// so its real-DOM auto-start guard cannot boot the page behind the test's
// back.

// --------------------------------------------------------------------------
// Minimal DOM simulation — only the surface settings.js uses.
// --------------------------------------------------------------------------

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.id = '';
    this.className = '';
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.value = '';
    this.open = false;
    this.offsetTop = 0;
    this.scrollTop = 0;
    this.parentElement = null;
    this.children = [];
    this._text = '';
    this._attrs = new Map();
    this._listeners = new Map();
  }

  get textContent() {
    return this._text;
  }

  set textContent(next) {
    this._text = String(next);
  }

  appendChild(node) {
    this.children.push(node);
    node.parentElement = this;
    return node;
  }

  setAttribute(name, value) {
    this._attrs.set(name, String(value));
    if (name === 'id') this.id = String(value);
    if (name === 'class') this.className = String(value);
  }

  getAttribute(name) {
    if (name === 'id') return this.id || null;
    if (name === 'class') return this.className || null;
    return this._attrs.get(name) ?? null;
  }

  removeAttribute(name) {
    this._attrs.delete(name);
  }

  addEventListener(type, handler) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(handler);
  }

  emit(type, event) {
    for (const handler of this._listeners.get(type) ?? []) handler(event);
  }

  closest(selector) {
    let node = this;
    while (node !== null) {
      if (matches(node, selector)) return node;
      node = node.parentElement;
    }
    return null;
  }

  querySelector(selector) {
    return descendants(this).find((node) => matches(node, selector)) ?? null;
  }

  querySelectorAll(selector) {
    return descendants(this).filter((node) => matches(node, selector));
  }

  showModal() {
    this.open = true;
  }

  close() {
    this.open = false;
  }
}

function descendants(node) {
  const out = [];
  for (const child of node.children) {
    out.push(child, ...descendants(child));
  }
  return out;
}

function matches(node, selector) {
  const attribute = selector.match(/^\[([^\]=]+)(?:="([^"]*)")?\]$/);
  if (attribute !== null) {
    const value = node.getAttribute(attribute[1]);
    return attribute[2] === undefined ? value !== null : value === attribute[2];
  }
  if (selector.startsWith('.')) {
    return String(node.className).split(/\s+/).includes(selector.slice(1));
  }
  return node.tagName === selector.toUpperCase();
}

class FakeDocument {
  constructor() {
    this.body = new FakeElement('body');
    this.documentElement = { dataset: {} };
    this.activeElement = null;
    this.elements = new Map();
  }

  register(node) {
    if (node.id) this.elements.set(node.id, node);
    return node;
  }

  getElementById(id) {
    return this.elements.get(id) ?? null;
  }

  querySelector(selector) {
    return descendants(this.body).find((node) => matches(node, selector)) ?? null;
  }

  querySelectorAll(selector) {
    return descendants(this.body).filter((node) => matches(node, selector));
  }
}

function h(tag, props = {}) {
  const node = new FakeElement(tag);
  for (const [key, value] of Object.entries(props)) {
    // Hyphenated names are attributes (`data-*`, `aria-*`); everything else
    // is a property the module reads directly.
    if (key.includes('-')) node.setAttribute(key, value);
    else node[key] = value;
  }
  return node;
}

/**
 * The parts of settings.html the wiring reads, with real parent links so
 * `closest('dialog')` and row-scoped queries behave.
 */
function buildDom() {
  const doc = new FakeDocument();

  function add(parent, tag, props = {}) {
    const node = doc.register(h(tag, props));
    parent.appendChild(node);
    return node;
  }

  // Header: the one head status all three places agree on.
  const head = add(doc.body, 'header', { className: 'page-head' });
  const status = add(head, 'span', { id: 'keys-status', className: 'status' });
  add(status, 'span', { 'data-legs-count': '' });

  // Providers card: three leg rows, each with the full key row surface.
  const providers = add(doc.body, 'section', { id: 'providers' });
  const card = add(providers, 'div', { className: 'card' });
  const notes = add(card, 'p', { id: 'keys-note', hidden: true });
  notes.setAttribute('data-note', 'keys');
  add(card, 'p', { id: 'keys-change', hidden: true });

  const legs = {};
  for (const id of ['stt', 'classifier', 'planner']) {
    const row = add(card, 'div', { className: 'provider' });
    row.setAttribute('data-key-leg', id);
    add(row, 'span', { 'data-key-env': '' });
    add(row, 'span', { 'data-key-tag': '', className: 'tag stop' });
    add(row, 'span', { 'data-key-mask': '' });
    add(row, 'span', { 'data-key-dot': '', className: 'dot' });
    add(row, 'span', { 'data-key-source': '' });
    add(row, 'span', { 'data-key-probe': '' });
    add(row, 'span', { 'data-key-detail': '', hidden: true });
    for (const action of ['test', 'replace', 'remove', 'connect']) {
      const button = add(row, 'button', { className: 'btn btn-sm' });
      button.setAttribute('data-key-action', action);
      if (action === 'connect') button.hidden = true;
    }
    legs[id] = row;
  }
  add(providers, 'code', { 'data-keys-foot-path': '' });

  // Settings sections, one row per switch/value in the schema.
  const settingsSections = {};
  const rows = {};
  function settingRow(field, { toggle = true } = {}) {
    const section = settingsSections[field] ?? providers;
    const row = add(section, 'div', { className: 'setting' });
    row.setAttribute('data-setting-row', field);
    const tag = add(row, 'span', { className: 'tag' });
    tag.setAttribute('data-setting-tag', '');
    tag.hidden = true;
    if (toggle) {
      const input = add(row, 'input', { type: 'checkbox', disabled: true });
      input.setAttribute('data-setting-toggle', field);
      if (field === 'vision_toggle') input.id = 'vision-toggle';
      doc.register(input);
    } else {
      const value = add(row, 'span', { className: 'value' });
      value.setAttribute('data-setting-value', field);
    }
    rows[field] = row;
  }

  const voice = add(doc.body, 'section', { id: 'voice' });
  settingsSections.voice = voice;
  const vision = add(doc.body, 'section', { id: 'vision' });
  settingsSections.vision = vision;
  const risk = add(doc.body, 'section', { id: 'risk' });
  settingsSections.risk = risk;
  const data = add(doc.body, 'section', { id: 'data' });
  settingsSections.data = data;

  settingRow('voice_capture');
  settingRow('input_modes', { toggle: false });
  settingRow('voice_verbosity', { toggle: false });
  settingRow('vision_toggle');
  settingRow('vision_needed_popup_toggle');
  settingRow('prewarm_cdp');
  settingRow('native_x11');

  add(data, 'span', { 'data-keys-stored': '' }).textContent = 'reading…';
  add(data, 'span', { 'data-keys-mode': '' }).textContent = 'mode …';
  add(data, 'span', { 'data-settings-reason': '' });
  for (const key of ['keys', 'settings', 'profile', 'episodes']) {
    const row = add(data, 'div', { className: 'datarow' });
    const code = add(row, 'code', {});
    code.setAttribute('data-data-path', key);
    const button = add(row, 'button', { className: 'btn btn-sm' });
    button.setAttribute('data-copy-path', key);
  }
  add(data, 'p', { id: 'settings-corrupt-note', hidden: true });
  add(data, 'p', { id: 'settings-warnings', hidden: true });

  // Write feedback above the sections.
  add(doc.body, 'p', { id: 'settings-notice', hidden: true });
  add(doc.body, 'p', { id: 'settings-note', hidden: true });

  // Sidebar provider rail.
  const rail = add(doc.body, 'div', { className: 'side-block' });
  for (const id of ['stt', 'classifier', 'planner']) {
    const link = add(rail, 'a', {});
    link.setAttribute('data-rail-leg', id);
    add(link, 'span', { 'data-rail-dot': '', className: 'dot' });
    add(link, 'span', { 'data-rail-name': '' });
    add(link, 'span', { 'data-rail-state': '' });
  }

  // Sticky TOC + the scroll region that owns the section offsets.
  const main = add(doc.body, 'div', { id: 'main', className: 'main-scroll' });
  const toc = add(doc.body, 'aside', { className: 'settings-toc' });
  for (const [id, offset] of [
    ['providers', 0],
    ['voice', 200],
    ['vision', 400],
    ['risk', 600],
    ['data', 800],
  ]) {
    const link = add(toc, 'a', {});
    link.setAttribute('href', `#${id}`);
    const section = doc.getElementById(id);
    if (section) section.offsetTop = offset;
  }
  // The main scroll region precedes the sections visually; wireToc only needs
  // the element, so keep the reference deterministic.
  main.scrollTop = 0;

  // Dialogs.
  const visionDialog = add(doc.body, 'dialog', { id: 'vision-dialog' });
  add(visionDialog, 'button', { 'data-close-dialog': '' });
  const preview = add(visionDialog, 'button', { id: 'vision-preview' });
  preview.setAttribute('data-preview', '');
  add(visionDialog, 'button', { id: 'vision-confirm' });

  const keyDialog = add(doc.body, 'dialog', { id: 'key-dialog' });
  add(keyDialog, 'h3', { 'data-key-title': '' });
  add(keyDialog, 'p', { 'data-key-sub': '' });
  add(keyDialog, 'code', { 'data-keys-dialog-path': '' });
  add(keyDialog, 'button', { 'data-close-dialog': '' });
  const keyInput = add(keyDialog, 'input', { id: 'key-input' });
  keyInput.value = '';
  const keySave = add(keyDialog, 'button', { id: 'key-save', disabled: true });

  const removeDialog = add(doc.body, 'dialog', { id: 'key-remove-dialog' });
  add(removeDialog, 'p', { 'data-key-remove-sub': '' });
  add(removeDialog, 'code', { 'data-keys-dialog-path': '' });
  add(removeDialog, 'button', { 'data-close-dialog': '' });
  add(removeDialog, 'button', { id: 'key-remove-confirm' });

  // Theme control.
  add(doc.body, 'button', { id: 'theme-toggle' });
  add(doc.body, 'span', { id: 'theme-label' });

  return {
    document: doc,
    legs,
    rows,
    status,
    main,
    toc,
    visionDialog,
    keyDialog,
    removeDialog,
    keyInput,
    keySave,
  };
}

// --------------------------------------------------------------------------
// Frame fixtures (shapes match backend/thera/composition.py)
// --------------------------------------------------------------------------

const NOW = 1_700_000_000;

function clock(seconds = NOW) {
  const date = new Date(seconds * 1000);
  return `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
}

function leg(overrides = {}) {
  return {
    leg: 'stt',
    provider: 'Deepgram',
    env: 'DEEPGRAM_API_KEY',
    present: true,
    masked: '••••••••7f2a',
    stored: true,
    source: 'key file',
    last_probe: { status: 'ok', at: NOW, detail: null },
    ...overrides,
  };
}

function keysFrame(overrides = {}) {
  return {
    keys: {
      path: '/home/you/.thera/keys.json',
      store: { status: 'ok', reason: null, mode: '0600' },
      legs: [
        leg(),
        leg({
          leg: 'classifier',
          provider: 'Groq',
          env: 'GROQ_API_KEY',
          masked: '••••••••c41d',
        }),
        leg({
          leg: 'planner',
          provider: 'Nebius Token Factory',
          env: 'NEBIUS_API_KEY',
          masked: '••••••••9b02',
        }),
      ],
      count: 3,
      stored: 3,
      last_change: null,
      ...overrides,
    },
  };
}

const VALUES = {
  vision_toggle: false,
  input_modes: 'hold-to-talk',
  vision_needed_popup_toggle: true,
  voice_verbosity: 'smart-on-error',
  prewarm_cdp: false,
  native_x11: false,
  voice_capture: false,
};

function settingsFrame(overrides = {}) {
  return {
    settings: {
      path: '/home/you/.thera/settings.json',
      home: '/home/you',
      values: { ...VALUES },
      boot_values: { ...VALUES },
      store: { status: 'ok', reason: null, warnings: [] },
      last_save: null,
      paths: {
        keys: '/home/you/.thera/keys.json',
        settings: '/home/you/.thera/settings.json',
        profile: '/home/you/.thera/pc_profile.json',
        episodes: '/home/you/.thera/memory/episodes.db',
      },
      ...overrides,
    },
  };
}

// --------------------------------------------------------------------------
// Harness
// --------------------------------------------------------------------------

let moduleCounter = 0;

/**
 * Import a fresh instance of the page module with no `document` global, then
 * install `page` plus a recording shell bridge. The auto-start guard therefore
 * never fires: every test drives `start()` itself.
 */
async function load(search = '') {
  const page = buildDom();
  const invokeCalls = [];
  const listenCalls = [];
  const listenHandlers = new Map();
  let invokeError = null;

  const bridge = {
    core: {
      invoke: async (command, args) => {
        invokeCalls.push({ command, args });
        if (invokeError) throw invokeError;
        return null;
      },
    },
    event: {
      listen: async (name, handler) => {
        listenCalls.push(name);
        listenHandlers.set(name, handler);
        return () => {};
      },
    },
  };

  const savedDocument = globalThis.document;
  delete globalThis.document;
  const mod = await import(`../src/hud/settings.js?case=${moduleCounter++}`);
  globalThis.document = page.document;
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
  globalThis.__TAURI__ = bridge;

  return {
    mod,
    page,
    invokeCalls,
    listenCalls,
    listenHandlers,
    setInvokeError(error) {
      invokeError = error;
    },
    setBridge(value) {
      globalThis.__TAURI__ = value;
    },
    fire(name, payload) {
      const handler = listenHandlers.get(name);
      assert.ok(handler, `no listener for ${name}`);
      handler({ payload });
    },
    restoreDocument() {
      globalThis.document = savedDocument;
    },
  };
}

function el(page, id) {
  const node = page.document.getElementById(id);
  assert.ok(node, `missing #${id}`);
  return node;
}

function q(page, selector) {
  const node = page.document.querySelector(selector);
  assert.ok(node, `missing ${selector}`);
  return node;
}

function qa(page, selector) {
  return page.document.querySelectorAll(selector);
}

function row(page, id) {
  const node = qa(page, '[data-key-leg]').find(
    (candidate) => candidate.getAttribute('data-key-leg') === id,
  );
  assert.ok(node, `missing key row ${id}`);
  return node;
}

function action(page, legId, name) {
  const node = row(page, legId)
    .querySelectorAll('[data-key-action]')
    .find((candidate) => candidate.getAttribute('data-key-action') === name);
  assert.ok(node, `missing ${name} on ${legId}`);
  return node;
}

function toggle(page, field) {
  const node = qa(page, '[data-setting-toggle]').find(
    (candidate) => candidate.getAttribute('data-setting-toggle') === field,
  );
  assert.ok(node, `missing switch ${field}`);
  return node;
}

function settingRow(page, field) {
  return qa(page, '[data-setting-row]').find(
    (candidate) => candidate.getAttribute('data-setting-row') === field,
  );
}

function rowTag(page, field) {
  return settingRow(page, field).querySelector('[data-setting-tag]');
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

async function flushMicrotasks() {
  await flush();
  await flush();
}

function invoked(harness, command) {
  return harness.invokeCalls.filter((call) => call.command === command);
}

// --------------------------------------------------------------------------
// Boot and real-mode frames
// --------------------------------------------------------------------------

test('boot subscribes to both frame channels then asks for both frames', async () => {
  const h = await load();
  await h.mod.start();
  await flush();

  assert.deepEqual(h.listenCalls, ['keys-event', 'settings-event']);
  assert.deepEqual(
    invoked(h, 'settings_status').length,
    1,
    'settings read asked for',
  );
  assert.deepEqual(invoked(h, 'keys_status').length, 1, 'keys read asked for');
  // Nothing is invented before the first frame.
  assert.equal(q(h.page, '[data-legs-count]').textContent, 'reading keys…');
  assert.equal(q(h.page, '[data-keys-stored]').textContent, 'reading…');
  for (const node of qa(h.page, '[data-data-path]')) {
    assert.equal(node.textContent, 'reading…');
  }
});

test('one keys frame drives head, rail, rows and stored count together', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());
  h.fire('keys-event', keysFrame());
  const status = el(h.page, 'keys-status');
  assert.equal(status.className, 'status live');
  assert.equal(q(h.page, '[data-legs-count]').textContent, '3 legs up');
  assert.equal(q(h.page, '[data-keys-stored]').textContent, '3 stored');
  assert.equal(q(h.page, '[data-keys-mode]').textContent, 'mode 0600');

  const stt = row(h.page, 'stt');
  assert.equal(stt.querySelector('[data-key-tag]').textContent, 'live');
  assert.equal(stt.querySelector('[data-key-tag]').className, 'tag ok');
  assert.equal(stt.querySelector('[data-key-mask]').textContent, '••••••••7f2a');
  assert.equal(stt.querySelector('[data-key-source]').textContent, 'key file');
  assert.equal(stt.querySelector('[data-key-probe]').textContent, `probed ${clock()}`);
  assert.equal(stt.querySelector('[data-key-detail]').hidden, true);

  const classifier = row(h.page, 'classifier');
  assert.equal(classifier.querySelector('[data-key-tag]').textContent, 'fallback');
  assert.match(classifier.querySelector('[data-key-detail]').textContent, /uncalibrated/);

  for (const link of qa(h.page, '[data-rail-leg]')) {
    const id = link.getAttribute('data-rail-leg');
    const state = link.querySelector('[data-rail-state]');
    if (id === 'classifier') {
      assert.equal(state.textContent, 'fallback');
      assert.equal(link.querySelector('[data-rail-dot]').className, 'dot warn');
    } else {
      assert.equal(state.textContent, 'live');
      assert.equal(link.querySelector('[data-rail-dot]').className, 'dot live');
    }
  }
  assert.equal(
    q(h.page, '[data-keys-foot-path]').textContent,
    '~/.thera/keys.json',
  );
  assert.equal(
    q(h.page, '[data-data-path="keys"]').textContent,
    '~/.thera/keys.json',
  );
});

test('an absent leg offers Connect and names the consequence; no green', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame({ count: 0, stored: 0 });
  frame.keys.legs = frame.keys.legs.map((entry) => ({
    ...entry,
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
  }));
  h.fire('keys-event', frame);

  assert.equal(q(h.page, '[data-legs-count]').textContent, 'no legs up');
  const stt = row(h.page, 'stt');
  assert.equal(stt.querySelector('[data-key-tag]').textContent, 'absent');
  assert.equal(stt.querySelector('[data-key-tag]').className, 'tag stop');
  assert.equal(stt.querySelector('[data-key-mask]').textContent, 'no key');
  assert.equal(stt.querySelector('[data-key-probe]').textContent, '');
  assert.equal(stt.querySelector('[data-key-source]').textContent, 'not connected');
  assert.match(stt.querySelector('[data-key-detail]').textContent, /end stopped/);
  assert.equal(action(h.page, 'stt', 'connect').hidden, false);
  assert.equal(action(h.page, 'stt', 'test').hidden, true);
  assert.equal(action(h.page, 'stt', 'replace').hidden, true);
  assert.equal(action(h.page, 'stt', 'remove').hidden, true);
  assert.equal(q(h.page, '[data-keys-stored]').textContent, '0 stored');
});

test('Test sends keys_probe and stays testing until a frame carries a result', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = null;
  h.fire('keys-event', frame);

  const stt = row(h.page, 'stt');
  assert.equal(stt.querySelector('[data-key-tag]').textContent, 'not tested');

  action(h.page, 'stt', 'test').emit('click');
  await flushMicrotasks();

  assert.deepEqual(invoked(h, 'keys_probe')[0].args, { leg: 'stt' });
  assert.equal(stt.querySelector('[data-key-tag]').textContent, 'testing…');
  assert.equal(stt.querySelector('[data-key-probe]').textContent, 'testing…');
  assert.equal(action(h.page, 'stt', 'test').disabled, true);
  assert.equal(action(h.page, 'stt', 'remove').disabled, true);

  // The green arrives only with the real result.
  const probed = keysFrame();
  probed.keys.legs[0].last_probe = { status: 'ok', at: NOW, detail: null };
  h.fire('keys-event', probed);
  assert.equal(stt.querySelector('[data-key-tag]').textContent, 'live');
  assert.equal(action(h.page, 'stt', 'test').disabled, false);
});

test('Connect opens the dialog, save sends keys_set, clears the input and probes', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame({ stored: 2 });
  frame.keys.legs[0] = {
    ...frame.keys.legs[0],
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
  };
  h.fire('keys-event', frame);

  action(h.page, 'stt', 'connect').emit('click');
  assert.equal(h.page.keyDialog.open, true);
  assert.match(q(h.page, '[data-key-title]').textContent, /Connect a Deepgram key/);
  assert.match(q(h.page, '[data-key-sub]').textContent, /DEEPGRAM_API_KEY/);
  // No settings frame has arrived, so `home` is unproven: the dialog names
  // the real absolute path rather than inventing `~`.
  assert.equal(
    q(h.page, '[data-keys-dialog-path]').textContent,
    '/home/you/.thera/keys.json',
  );
  // Once the settings frame proves home, the same path shortens.
  h.fire('settings-event', settingsFrame());
  assert.equal(
    q(h.page, '[data-keys-dialog-path]').textContent,
    '~/.thera/keys.json',
  );
  assert.equal(h.page.keySave.disabled, true);

  h.page.keyInput.value = '  sample-deepgram-key7f2a  ';
  h.page.keyInput.emit('input');
  assert.equal(h.page.keySave.disabled, false);

  h.page.keySave.emit('click');
  await flushMicrotasks();
  assert.equal(h.page.keyDialog.open, false);
  assert.equal(h.page.keyInput.value, '', 'the secret never stays in the DOM');
  const sets = invoked(h, 'keys_set');
  assert.equal(sets.length, 1);
  assert.deepEqual(sets[0].args, { leg: 'stt', key: 'sample-deepgram-key7f2a' });
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'testing…');

  // The saved key is probed once the frame confirms it is present.
  const saved = keysFrame();
  saved.keys.legs[0].last_probe = null;
  h.fire('keys-event', saved);
  assert.equal(invoked(h, 'keys_probe').length, 1);
  assert.deepEqual(invoked(h, 'keys_probe')[0].args, { leg: 'stt' });
});

test('a refused keys_set keeps the reason and never probes the old key', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame({ stored: 2 });
  frame.keys.legs[0] = {
    ...frame.keys.legs[0],
    present: false,
    masked: null,
    stored: false,
    source: 'absent',
    last_probe: null,
  };
  h.fire('keys-event', frame);

  h.setInvokeError(new Error('could not write keys: Permission denied'));
  action(h.page, 'stt', 'connect').emit('click');
  h.page.keyInput.value = 'sample-deepgram-key7f2a';
  h.page.keyInput.emit('input');
  h.page.keySave.emit('click');
  await flushMicrotasks();

  const note = el(h.page, 'keys-note');
  assert.equal(note.hidden, false);
  assert.match(note.textContent, /key was not saved/);
  assert.match(note.textContent, /Permission denied/);
  // The row stays absent: the old (no) key is not painted green, and no probe
  // is sent for a key that was never stored.
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'absent');
  assert.equal(invoked(h, 'keys_probe').length, 0);
});

test('a refused probe is labelled and stops the transient state', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = null;
  h.fire('keys-event', frame);

  h.setInvokeError(new Error('Agent Backend is not running'));
  action(h.page, 'stt', 'test').emit('click');
  await flushMicrotasks();

  const note = el(h.page, 'keys-note');
  assert.equal(note.hidden, false);
  assert.match(note.textContent, /probe was not sent/);
  assert.match(note.textContent, /Agent Backend is not running/);
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'not tested');
});

test('Remove is two-step and only the confirmation sends keys_remove', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('keys-event', keysFrame());

  action(h.page, 'planner', 'remove').emit('click');
  assert.equal(h.page.removeDialog.open, true);
  assert.match(
    q(h.page, '[data-key-remove-sub]').textContent,
    /Nebius Token Factory · ••••••••9b02 · key file/,
  );
  assert.equal(invoked(h, 'keys_remove').length, 0);

  el(h.page, 'key-remove-confirm').emit('click');
  await flushMicrotasks();
  assert.equal(h.page.removeDialog.open, false);
  assert.deepEqual(invoked(h, 'keys_remove')[0].args, { leg: 'planner' });
});

test('the transient testing flag survives a frame that names no new result', async () => {
  const h = await load();
  await h.mod.start();
  const frame = keysFrame();
  frame.keys.legs[0].last_probe = null;
  h.fire('keys-event', frame);

  action(h.page, 'stt', 'test').emit('click');
  await flushMicrotasks();
  h.fire('keys-event', frame);
  // The old frame still carries no probe: the row must stay testing rather
  // than flip to "not tested" and claim the check finished.
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'testing…');
});

test('a probe that is never answered stops testing with a labelled notice', async () => {
  const h = await load();
  const timers = [];
  const realSetTimeout = globalThis.setTimeout;
  const realClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const timer = { fn, ms, unref() {} };
    timers.push(timer);
    return timer;
  };
  globalThis.clearTimeout = () => {};

  try {
    await h.mod.start();
    await flush();
    h.fire('settings-event', settingsFrame());
    h.fire('keys-event', keysFrame());
    timers.length = 0;

    action(h.page, 'stt', 'test').emit('click');
    await flushMicrotasks();
    assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'testing…');

    const waits = timers.filter((timer) => timer.ms === 10_000);
    assert.equal(waits.length, 1);
    waits[0].fn();

    // The row falls back to the last real result, and the silence is named.
    assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'live');
    assert.equal(action(h.page, 'stt', 'test').disabled, false);
    assert.match(el(h.page, 'keys-note').textContent, /probe was not confirmed within 10s/);
  } finally {
    globalThis.setTimeout = realSetTimeout;
    globalThis.clearTimeout = realClearTimeout;
  }
});

// --------------------------------------------------------------------------
// Settings values and dialogs
// --------------------------------------------------------------------------

test('the settings frame fills values and tags: stored-only and corrupt store', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());

  assert.equal(toggle(h.page, 'voice_capture').checked, false);
  assert.equal(toggle(h.page, 'voice_capture').disabled, false);
  assert.equal(toggle(h.page, 'vision_needed_popup_toggle').checked, true);
  assert.equal(q(h.page, '[data-setting-value="input_modes"]').textContent, 'hold-to-talk');
  assert.equal(q(h.page, '[data-setting-value="voice_verbosity"]').textContent, 'smart-on-error');
  assert.equal(rowTag(h.page, 'input_modes').textContent, 'stored · not wired');
  assert.equal(rowTag(h.page, 'voice_verbosity').textContent, 'stored · not wired');
  assert.equal(rowTag(h.page, 'voice_capture').hidden, true);
  assert.equal(q(h.page, '[data-data-path="episodes"]').textContent, '~/.thera/memory/episodes.db');
  for (const button of qa(h.page, '[data-copy-path]')) assert.equal(button.disabled, false);

  const corrupt = settingsFrame({
    store: {
      status: 'corrupt',
      reason: 'settings file /home/you/.thera/settings.json: setting voice_capture must be a boolean',
      warnings: ['unknown setting key(s) kept: future_flag'],
    },
  });
  h.fire('settings-event', corrupt);
  assert.equal(el(h.page, 'settings-corrupt-note').hidden, false);
  assert.match(q(h.page, '[data-settings-reason]').textContent, /voice_capture/);
  assert.equal(el(h.page, 'settings-warnings').hidden, false);
  assert.match(el(h.page, 'settings-warnings').textContent, /future_flag/);
  // A corrupt file is not a writable default.
  assert.equal(toggle(h.page, 'voice_capture').disabled, true);
});

test('a boot-only switch sends settings_set and reports applies next launch', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());

  const voice = toggle(h.page, 'voice_capture');
  voice.checked = true;
  voice.emit('change');
  await flushMicrotasks();

  assert.deepEqual(invoked(h, 'settings_set')[0].args, {
    field: 'voice_capture',
    value: true,
  });

  // The backend's refreshed frame is the only source of the tag.
  h.fire(
    'settings-event',
    settingsFrame({
      values: { ...VALUES, voice_capture: true },
      last_save: { field: 'voice_capture', saved: true, at: NOW, reason: null },
    }),
  );
  assert.equal(toggle(h.page, 'voice_capture').checked, true);
  assert.equal(rowTag(h.page, 'voice_capture').textContent, 'applies next launch');
  assert.equal(rowTag(h.page, 'voice_capture').className, 'tag warn');
  assert.equal(el(h.page, 'settings-notice').hidden, false);
  assert.equal(el(h.page, 'settings-notice').textContent, `Saved ${clock()}`);
  assert.equal(el(h.page, 'settings-notice').className, 'settings-notice ok');
});

test('a refused settings write names the field and never claims it applies later', async () => {
  const h = await load();
  await h.mod.start();
  h.fire(
    'settings-event',
    settingsFrame({
      values: { ...VALUES, voice_capture: true },
      last_save: {
        field: 'voice_capture',
        saved: false,
        at: null,
        reason: 'could not write settings: Read-only file system',
      },
    }),
  );

  assert.equal(rowTag(h.page, 'voice_capture').textContent, 'not saved');
  assert.equal(rowTag(h.page, 'voice_capture').className, 'tag warn');
  assert.equal(rowTag(h.page, 'voice_capture').hidden, false);
  const notice = el(h.page, 'settings-notice');
  assert.equal(notice.hidden, false);
  assert.match(notice.textContent, /Not saved — could not write settings/);
  assert.equal(notice.className, 'settings-notice warn');
});

test('vision needs the disclosure first: no write until the user stores it', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());

  const vision = toggle(h.page, 'vision_toggle');
  vision.checked = true;
  vision.emit('change');
  await flushMicrotasks();

  assert.equal(h.page.visionDialog.open, true);
  assert.equal(vision.checked, false, 'the switch does not jump on before the dialog');
  assert.equal(invoked(h, 'settings_set').length, 0);

  // Confirming stores the preference; only then is a write sent.
  el(h.page, 'vision-confirm').emit('click');
  await flushMicrotasks();
  assert.deepEqual(invoked(h, 'settings_set')[0].args, {
    field: 'vision_toggle',
    value: true,
  });

  // A bare preview (no pending enable) never writes either.
  h.page.visionDialog.close();
  const before = invoked(h, 'settings_set').length;
  el(h.page, 'vision-preview').emit('click');
  assert.equal(h.page.visionDialog.open, true);
  el(h.page, 'vision-confirm').emit('click');
  await flushMicrotasks();
  assert.equal(invoked(h, 'settings_set').length, before);
});

test('a frame confirms only its own field; another switch stays held', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());

  const voice = toggle(h.page, 'voice_capture');
  voice.checked = true;
  voice.emit('change');
  await flushMicrotasks();

  const prewarm = toggle(h.page, 'prewarm_cdp');
  prewarm.checked = true;
  prewarm.emit('change');
  await flushMicrotasks();

  assert.equal(voice.disabled, true);
  assert.equal(prewarm.disabled, true);

  // This frame reports on voice_capture only. prewarm_cdp's own confirmation
  // is still outstanding, so its switch must not be released by this frame.
  h.fire(
    'settings-event',
    settingsFrame({
      values: { ...VALUES, voice_capture: true, prewarm_cdp: true },
      last_save: { field: 'voice_capture', saved: true, at: NOW, reason: null },
    }),
  );
  assert.equal(voice.disabled, false);
  assert.equal(prewarm.disabled, true);
});

test('a failed settings command keeps its notice instead of being cleared', async () => {
  const h = await load();
  await h.mod.start();
  h.fire('settings-event', settingsFrame());

  h.setInvokeError(new Error('no Agent Backend supervisor: settings command not sent'));
  const voice = toggle(h.page, 'voice_capture');
  voice.checked = true;
  voice.emit('change');
  await flushMicrotasks();

  const notice = el(h.page, 'settings-notice');
  assert.equal(notice.hidden, false);
  assert.equal(notice.className, 'settings-notice warn');
  assert.match(notice.textContent, /Not saved — no Agent Backend supervisor/);
  // The switch is usable again so the user can retry.
  assert.equal(voice.disabled, false);
});

test('an unconfirmed write re-enables the switch and says it is unconfirmed', async () => {
  const h = await load();
  const timers = [];
  const realSetTimeout = globalThis.setTimeout;
  const realClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const timer = { fn, ms, unref() {} };
    timers.push(timer);
    return timer;
  };
  globalThis.clearTimeout = () => {};

  try {
    await h.mod.start();
    await flush();
    h.fire('settings-event', settingsFrame());
    timers.length = 0;

    const voice = toggle(h.page, 'voice_capture');
    voice.checked = true;
    voice.emit('change');
    await flushMicrotasks();
    assert.equal(voice.disabled, true, 'held while the write is in flight');

    const waits = timers.filter((timer) => timer.ms === 10_000);
    assert.equal(waits.length, 1);
    waits[0].fn();

    const notice = el(h.page, 'settings-notice');
    assert.equal(notice.hidden, false);
    assert.match(notice.textContent, /did not confirm the write within 10s/);
    assert.equal(voice.disabled, false, 'the control is not stuck disabled');
  } finally {
    globalThis.setTimeout = realSetTimeout;
    globalThis.clearTimeout = realClearTimeout;
  }
});

// --------------------------------------------------------------------------
// Copy, TOC, theme, failure labels
// --------------------------------------------------------------------------

test('copy writes the absolute path and says so; a clipboard failure is labelled', async () => {
  const h = await load();
  const writes = [];
  const originalNavigator = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  const setClipboard = (clipboard) => {
    Object.defineProperty(globalThis, 'navigator', {
      value: { clipboard },
      configurable: true,
      writable: true,
    });
  };
  setClipboard({
    writeText: async (text) => {
      writes.push(text);
    },
  });
  try {
    await h.mod.start();
    h.fire('settings-event', settingsFrame());

    const keysButton = q(h.page, '[data-copy-path="keys"]');
    keysButton.emit('click');
    await flushMicrotasks();
    assert.deepEqual(writes, ['/home/you/.thera/keys.json']);
    assert.equal(keysButton.textContent, 'Copied');

    setClipboard({
      writeText: async () => {
        throw new Error('clipboard blocked');
      },
    });
    const episodesButton = q(h.page, '[data-copy-path="episodes"]');
    episodesButton.emit('click');
    await flushMicrotasks();
    assert.equal(episodesButton.textContent, 'Copy failed');
  } finally {
    if (originalNavigator) Object.defineProperty(globalThis, 'navigator', originalNavigator);
  }
});

test('the section index follows the scroll region', async () => {
  const h = await load();
  await h.mod.start();

  const current = () =>
    h.page.toc
      .querySelectorAll('a')
      .filter((link) => link.getAttribute('aria-current') === 'location')
      .map((link) => link.getAttribute('href'));

  assert.deepEqual(current(), ['#providers']);
  h.page.main.scrollTop = 500;
  h.page.main.emit('scroll');
  assert.deepEqual(current(), ['#risk']);
  h.page.main.scrollTop = 0;
  h.page.main.emit('scroll');
  assert.deepEqual(current(), ['#providers']);
});

test('the theme toggle switches the document and remembers the choice', async () => {
  const h = await load();
  await h.mod.start();

  assert.equal(h.page.document.documentElement.dataset.theme, 'dark');
  assert.equal(el(h.page, 'theme-label').textContent, 'Light');
  el(h.page, 'theme-toggle').emit('click');
  assert.equal(h.page.document.documentElement.dataset.theme, 'light');
  assert.equal(el(h.page, 'theme-label').textContent, 'Dark');
  assert.equal(globalThis.localStorage.getItem('thera-theme'), 'light');
});

test('a missing desktop bridge is a labelled failure, never a blank page', async () => {
  const h = await load();
  h.setBridge(null);
  await h.mod.start();
  await flush();

  assert.equal(q(h.page, '[data-legs-count]').textContent, 'keys unavailable');
  const note = el(h.page, 'keys-note');
  assert.equal(note.hidden, false);
  assert.match(note.textContent, /no Desktop Shell bridge/);
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'unavailable');
  for (const button of qa(h.page, '[data-key-action]')) assert.equal(button.disabled, true);
  for (const node of qa(h.page, '[data-data-path]')) {
    assert.equal(node.textContent, 'path unavailable');
  }
  assert.equal(invoked(h, 'settings_status').length, 0);
  assert.equal(invoked(h, 'keys_status').length, 0);
});

test('a missing frame becomes a labelled timeout, not silent "reading…"', async () => {
  const h = await load();
  const timers = [];
  const realSetTimeout = globalThis.setTimeout;
  const realClearTimeout = globalThis.clearTimeout;
  globalThis.setTimeout = (fn, ms) => {
    const timer = { fn, ms, unref() {} };
    timers.push(timer);
    return timer;
  };
  globalThis.clearTimeout = () => {};

  try {
    await h.mod.start();
    await flush();
    const waits = timers.filter((timer) => timer.ms === 10_000);
    assert.equal(waits.length, 2, 'one timer per frame');
    for (const timer of waits) timer.fn();
  } finally {
    globalThis.setTimeout = realSetTimeout;
    globalThis.clearTimeout = realClearTimeout;
  }

  assert.equal(q(h.page, '[data-legs-count]').textContent, 'keys unavailable');
  assert.match(el(h.page, 'keys-note').textContent, /did not send a keys frame within 10s/);
  assert.match(el(h.page, 'settings-note').textContent, /did not send a settings frame within 10s/);
});

// --------------------------------------------------------------------------
// Demo hooks (browser review)
// --------------------------------------------------------------------------

test('a live bridge wins over a demo hook: canned frames never pose as real', async () => {
  const h = await load('?demo=1');
  await h.mod.start();
  await flush();

  assert.deepEqual(h.listenCalls, ['keys-event', 'settings-event']);
  assert.equal(invoked(h, 'keys_status').length, 1);
  // No canned frame was painted: the page waits for the backend's own frames.
  assert.equal(q(h.page, '[data-legs-count]').textContent, 'reading keys…');
});

test('demo mode renders canned frames without the shell bridge', async () => {
  const h = await load('?demo=1');
  h.setBridge(undefined);
  await h.mod.start();

  assert.deepEqual(h.invokeCalls, []);
  assert.deepEqual(h.listenCalls, []);
  assert.equal(q(h.page, '[data-legs-count]').textContent, '3 legs up');
  assert.equal(row(h.page, 'stt').querySelector('[data-key-tag]').textContent, 'live');
  assert.equal(row(h.page, 'classifier').querySelector('[data-key-tag]').textContent, 'fallback');
  assert.equal(q(h.page, '[data-keys-stored]').textContent, '3 stored');
  assert.equal(toggle(h.page, 'voice_capture').checked, true);
  assert.equal(q(h.page, '[data-data-path="profile"]').textContent, '~/.thera/pc_profile.json');
});

test('demo hooks expose the absent and rejected key states', async () => {
  const absent = await load('?demo=1&keys=absent');
  absent.setBridge(undefined);
  await absent.mod.start();
  assert.equal(q(absent.page, '[data-legs-count]').textContent, 'no legs up');
  assert.equal(action(absent.page, 'stt', 'connect').hidden, false);
  assert.equal(q(absent.page, '[data-keys-stored]').textContent, '0 stored');

  const rejected = await load('?demo=1&keys=rejected');
  rejected.setBridge(undefined);
  await rejected.mod.start();
  assert.equal(row(rejected.page, 'planner').querySelector('[data-key-tag]').textContent, 'rejected');
  assert.equal(q(rejected.page, '[data-legs-count]').textContent, '2 legs up');
  assert.match(
    row(rejected.page, 'planner').querySelector('[data-key-detail]').textContent,
    /HTTP 401/,
  );
});
