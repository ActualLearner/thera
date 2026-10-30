import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 25: the Memory page wiring. The pure view model is covered in
// memory-view.test.mjs; this file drives the real render/search/dialog paths
// with a minimal in-DOM simulation, the same way app.test.mjs does for the
// console. No DOM library, no network, no backend.

const memory = await import('../src/hud/memory.js');

// --------------------------------------------------------------------------
// Minimal DOM simulation — only the surface memory.js uses.
// --------------------------------------------------------------------------

class FakeElement {
  constructor(tag) {
    this.tagName = String(tag || 'div').toUpperCase();
    this.children = [];
    this.hidden = false;
    this.value = '';
    this.className = '';
    this.title = '';
    this.type = '';
    this.open = false;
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
      if (node && typeof node === 'object') node.parentElement = this;
    }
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

  showModal() {
    this.open = true;
  }

  close() {
    this.open = false;
  }
}

class FakeDocument {
  constructor(elements) {
    this.elements = elements;
    this.documentElement = { dataset: {} };
    this.activeElement = null;
  }

  getElementById(id) {
    return this.elements.get(id) ?? null;
  }

  createElement(tag) {
    const node = new FakeElement(tag);
    node.ownerDocument = this;
    return node;
  }

  createElementNS(_namespace, tag) {
    return this.createElement(tag);
  }
}

const IDS = [
  'memory-status',
  'ep-search',
  'filter-count',
  'episode-list',
  'memory-empty',
  'no-results',
  'no-results-clear',
  'machine-facts',
  'machine-note',
  'store-total',
  'store-size',
  'store-path',
  'store-note',
  'episode-dialog',
  'ep-time',
  'ep-title',
  'ep-tag',
  'ep-result',
  'ep-detail',
  'ep-rationale',
  'ep-steps',
  'ep-confidence',
  'ep-path',
  'ep-close',
  'theme-toggle',
  'theme-label',
];

function makeDom() {
  const elements = new Map();
  for (const id of IDS) {
    const node = new FakeElement(id === 'ep-search' ? 'input' : 'div');
    node.id = id;
    elements.set(id, node);
  }
  return { elements, document: new FakeDocument(elements) };
}

const dom = makeDom();

// Set the globals AFTER importing memory.js so its auto-start guard (which
// looks for a real #episode-list) does not boot the page during import.
globalThis.document = dom.document;
globalThis.localStorage = {
  store: new Map(),
  getItem(key) {
    return this.store.has(key) ? this.store.get(key) : null;
  },
  setItem(key, value) {
    this.store.set(key, String(value));
  },
  removeItem(key) {
    this.store.delete(key);
  },
};
globalThis.location = { search: '' };

const invokeCalls = [];
const listenCalls = [];
const listenHandlers = new Map();
let invokeError = null;

function setBridge(present) {
  if (!present) {
    globalThis.__TAURI__ = null;
    return;
  }
  globalThis.__TAURI__ = {
    core: {
      invoke: async (cmd, args) => {
        invokeCalls.push({ cmd, args });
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
}

function el(id) {
  return dom.elements.get(id);
}

function walk(node) {
  const out = [node];
  for (const child of node.children ?? []) {
    if (child && typeof child === 'object') out.push(...walk(child));
  }
  return out;
}

function byClass(root, cls) {
  return walk(root).filter(
    (node) => typeof node.className === 'string' && node.className.split(/\s+/).includes(cls),
  );
}

function byTag(root, tag) {
  return walk(root).filter((node) => node.tagName === tag.toUpperCase());
}

function rows() {
  return byClass(el('episode-list'), 'episode');
}

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

function step(tool, args) {
  return { tool, args };
}

function result(tool, args, exitCode = 0, reason = null) {
  return { tool, args, exit_code: exitCode, reason, ok: exitCode === 0 && reason === null };
}

function episode(overrides = {}) {
  const steps = [step('xdg-open', { target: 'firefox' }), step('xdotool', { command: 'type flights' })];
  return {
    timestamp: Date.now() / 1000 - 60,
    transcript: 'open firefox and search for flights',
    confidence: 0.9,
    rationale: 'the user asked for flights',
    steps,
    results: steps.map((s) => result(s.tool, s.args)),
    ...overrides,
  };
}

function frame(episodes, overrides = {}) {
  return {
    memory: {
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: 151552,
        count: episodes.length,
        readable: true,
        reason: null,
      },
      episodes,
      total: episodes.length,
      machine: {
        session: 'x11',
        apps: 214,
        flatpak: 3,
        path_binaries: 1204,
        common_dirs: ['/home/you/projects'],
        home: '/home/you',
        generated_at: Date.now() / 1000,
      },
      ...overrides,
    },
  };
}

/** Drop every wired listener so each test re-wires from scratch. */
function clearListeners() {
  for (const node of dom.elements.values()) node._listeners = new Map();
}

test.beforeEach(() => {
  memory.reset();
  clearListeners();
  invokeCalls.length = 0;
  listenCalls.length = 0;
  listenHandlers.clear();
  invokeError = null;
  setBridge(true);
  globalThis.location.search = '';
  dom.document.documentElement.dataset.theme = 'dark';
  dom.document.activeElement = null;
  globalThis.localStorage.store.clear();
  el('ep-search').value = '';
  el('episode-list').children = [];
  el('machine-facts').children = [];
  el('ep-steps').children = [];
  el('memory-empty').hidden = true;
  el('no-results').hidden = true;
  el('episode-dialog').open = false;
  el('episode-dialog').className = '';
});

test.afterEach(() => {
  globalThis.__TAURI__ = null;
});

// --------------------------------------------------------------------------
// Real mode: the backend frame is the only source of rows
// --------------------------------------------------------------------------

test('real mode asks for a bounded page and renders the relayed frame', async () => {
  await memory.start();
  await flush();

  assert.deepEqual(
    invokeCalls.map((c) => c.cmd),
    ['memory_episodes'],
    'the page asks the shell exactly once at boot',
  );
  assert.equal(invokeCalls[0].args.limit, 200, 'the request is a bounded page');
  assert.ok(listenCalls.includes('memory-event'), 'the page listens for the relayed frame');

  const rowsIn = [
    episode({ transcript: 'open firefox and search for flights' }),
    episode({ timestamp: Date.now() / 1000 - 120, transcript: 'turn on night light' }),
  ];
  memory.ingestMemory(frame(rowsIn));

  assert.equal(el('memory-status').textContent, '2 episodes');
  assert.equal(el('filter-count').textContent, '2 episodes');
  assert.equal(el('store-total').textContent, '2');
  assert.equal(el('store-size').textContent, 'episodes · 148 KB');
  assert.equal(el('store-path').textContent, '/home/you/.thera/memory/episodes.db');
  assert.equal(rows().length, 2, 'one row per stored episode');
  assert.equal(byClass(el('machine-facts'), 'fact').length, 4, 'four real machine facts');
  assert.match(el('machine-note').textContent, /Rescan is not wired yet/);
});

test('the head status keeps the full store total, not the page length', () => {
  const rowsIn = [episode({ transcript: 'a' }), episode({ transcript: 'b' })];
  memory.ingestMemory(frame(rowsIn, { total: 9 }));
  assert.equal(el('memory-status').textContent, '9 episodes');
  assert.equal(el('filter-count').textContent, '2 of 9 episodes');
  assert.match(el('store-note').textContent, /Showing the newest 2/);
});

// --------------------------------------------------------------------------
// Search: live filter, hidden groups, no-results + clear
// --------------------------------------------------------------------------

test('search filters rows live, hides empty groups and shows a designed no-results block', async () => {
  await memory.start();
  memory.ingestMemory(
    frame([
      episode({ transcript: 'open firefox and search for flights' }),
      episode({ timestamp: Date.now() / 1000 - 120, transcript: 'turn on night light' }),
    ]),
  );
  assert.equal(rows().length, 2);

  const input = el('ep-search');
  input.value = 'FLIGHTS';
  input.emit('input', {});
  assert.equal(rows().length, 1, 'one matching row');
  assert.equal(el('filter-count').textContent, '1 matching');
  assert.equal(byClass(el('episode-list'), 'day').length, 1, 'an empty day group is hidden');
  assert.equal(el('no-results').hidden, true);

  input.value = 'zzz';
  input.emit('input', {});
  assert.equal(rows().length, 0);
  assert.equal(el('no-results').hidden, false, 'the designed no-results block is shown');
  assert.equal(el('memory-empty').hidden, true);

  el('no-results-clear').emit('click', {});
  assert.equal(input.value, '', 'clear empties the query');
  assert.equal(rows().length, 2, 'and restores every row');
  assert.equal(el('no-results').hidden, true);
});

test('search highlights every literal match in amber marks', async () => {
  await memory.start();
  memory.ingestMemory(frame([episode({ transcript: 'fire and fireworks' })]));
  const input = el('ep-search');
  input.value = 'fire';
  input.emit('input', {});
  const marks = byTag(el('episode-list'), 'mark');
  assert.equal(marks.length, 2);
  assert.deepEqual(
    marks.map((m) => m.textContent),
    ['fire', 'fire'],
  );
});

// --------------------------------------------------------------------------
// Dialog: real time, quote, outcome, action list and store path
// --------------------------------------------------------------------------

test('clicking an episode opens the dialog with only recorded facts', async () => {
  await memory.start();
  const rowsIn = [
    episode({
      transcript: 'turn on night light',
      steps: [
        step('bash', { command: 'enable night light' }),
        step('bash', { command: 'pin schedule' }),
        step('bash', { command: 'set from' }),
        step('bash', { command: 'set to' }),
      ],
      results: [
        result('bash', { command: 'enable night light' }),
        result('bash', { command: 'pin schedule' }),
      ],
    }),
  ];
  memory.ingestMemory(frame(rowsIn));

  rows()[0].emit('click', {});

  assert.equal(el('episode-dialog').open, true);
  assert.match(el('ep-title').textContent, /turn on night light/);
  assert.equal(el('ep-tag').textContent, 'partial');
  assert.equal(el('ep-tag').className, 'tag warn');
  assert.match(el('ep-detail').textContent, /2 of 4 planned steps/);
  assert.match(el('ep-rationale').textContent, /Planned because: the user asked for flights/);
  assert.equal(el('ep-result').textContent, '2 of 4 steps');
  assert.equal(el('ep-steps').children.length, 4, 'every planned step is listed');
  assert.match(el('ep-steps').children[2].textContent, /not run/);
  assert.equal(el('ep-path').textContent, '/home/you/.thera/memory/episodes.db');
  assert.match(el('ep-confidence').textContent, /Stored confidence 0\.90/);

  el('ep-close').emit('click', {});
  assert.equal(el('episode-dialog').open, false);
});

test('the dialog labels an absent confidence instead of inventing one', async () => {
  await memory.start();
  memory.ingestMemory(frame([{ ...episode(), confidence: null }]));
  rows()[0].emit('click', {});
  assert.match(el('ep-confidence').textContent, /No confidence was recorded/);
});

test('a failed step names the recorded exit, never a duration', async () => {
  await memory.start();
  const rowsIn = [
    episode({
      results: [
        result('xdg-open', { target: 'firefox' }),
        result('xdotool', { command: 'type flights' }, 1, null),
      ],
    }),
  ];
  memory.ingestMemory(frame(rowsIn));
  assert.match(rows()[0].textContent, /exit 1/);
  assert.doesNotMatch(rows()[0].textContent, /\d+(\.\d+)?s\b/, 'no invented elapsed time');
});

// --------------------------------------------------------------------------
// Empty vs unavailable: different states, different copy
// --------------------------------------------------------------------------

test('a readable empty store says turns appear after the first goal', () => {
  memory.ingestMemory(frame([], { total: 0 }));
  assert.equal(el('memory-status').textContent, '0 episodes');
  assert.equal(el('memory-empty').hidden, false);
  assert.match(el('memory-empty').textContent, /Turns appear here after the first goal/);
  assert.equal(rows().length, 0);
});

test('an unreadable store is labelled, never shown as an empty log', () => {
  memory.ingestMemory(
    frame([], {
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: null,
        count: null,
        readable: false,
        reason: 'episode store unreadable at /home/you/.thera/memory/episodes.db',
      },
      total: 0,
    }),
  );
  assert.equal(el('memory-status').textContent, 'memory unavailable');
  assert.match(el('memory-status').className, /attention/);
  assert.equal(rows().length, 0);
  assert.equal(el('memory-empty').hidden, false);
  assert.match(el('memory-empty').textContent, /unreadable/);
  assert.equal(el('store-total').textContent, '—');
  assert.equal(el('store-size').textContent, 'unreadable');
});

test('a readable store whose rows cannot be read never reads as an empty log', () => {
  memory.ingestMemory(
    frame([], {
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: 151552,
        count: 1,
        readable: true,
        reason: null,
      },
      total: 1,
      skipped: 1,
    }),
  );
  assert.equal(el('memory-status').textContent, 'memory unavailable');
  assert.equal(rows().length, 0);
  assert.equal(el('memory-empty').hidden, false);
  assert.match(el('memory-empty').textContent, /Some episodes could not be read\./);
  assert.match(
    el('memory-empty').textContent,
    /The store reports 1 episodes, but none could be read\./,
  );
  assert.doesNotMatch(el('memory-empty').textContent, /Turns appear/);
  assert.match(el('store-note').textContent, /none could be read/);
  assert.doesNotMatch(el('store-note').textContent, /Showing the newest 0\./);
});

test('the store card names unreadable rows beside the real rows', () => {
  memory.ingestMemory(
    frame([episode({ transcript: 'open firefox' })], {
      total: 2,
      skipped: 1,
      store: {
        path: '/home/you/.thera/memory/episodes.db',
        bytes: 151552,
        count: 2,
        readable: true,
        reason: null,
      },
    }),
  );
  assert.equal(el('memory-status').textContent, '2 episodes');
  assert.equal(rows().length, 1);
  assert.match(el('store-note').textContent, /Showing the newest 1\./);
  assert.match(el('store-note').textContent, /1 stored episode could not be read\./);
});

test('without a shell bridge the page names the missing piece and fills no rows', async () => {
  setBridge(false);
  await memory.start();

  assert.equal(rows().length, 0);
  assert.equal(el('memory-status').textContent, 'memory unavailable');
  assert.match(el('memory-empty').textContent, /no Desktop Shell bridge/);
  assert.equal(el('store-size').textContent, 'not connected');
});

test('a rejected memory query is labelled with the shell error', async () => {
  invokeError = new Error('Agent Backend is not running: memory query not sent');
  await memory.start();
  await flush();

  assert.equal(rows().length, 0);
  assert.equal(el('memory-status').textContent, 'memory unavailable');
  assert.match(el('memory-empty').textContent, /did not answer the memory query/);
  assert.match(el('memory-empty').textContent, /Agent Backend is not running/);
});

test('a rejected subscription is labelled with the shell error', async () => {
  globalThis.__TAURI__ = {
    core: { invoke: async () => null },
    event: {
      listen: async () => {
        throw new Error('channel closed');
      },
    },
  };
  await memory.start();

  assert.deepEqual(invokeCalls, [], 'the query is not sent when the subscribe failed');
  assert.equal(el('memory-status').textContent, 'memory unavailable');
  assert.match(el('memory-empty').textContent, /could not subscribe to memory frames/);
  assert.match(el('memory-empty').textContent, /channel closed/);
});

// --------------------------------------------------------------------------
// Demo mode and theme
// --------------------------------------------------------------------------

test('demo mode renders the canned frame without touching the shell', async () => {
  globalThis.location.search = '?demo=1';
  await memory.start();

  assert.deepEqual(invokeCalls, [], 'demo never asks the backend');
  assert.equal(listenCalls.length, 0, 'demo never subscribes to the shell');
  assert.ok(rows().length >= 3, 'the demo has real-looking rows to review');
  assert.match(el('memory-status').textContent, /episodes$/);
  assert.equal(el('memory-empty').hidden, true);
});

test('?demo=0 disables the demo and takes the real shell path', async () => {
  globalThis.location.search = '?demo=0';
  await memory.start();
  await flush();

  assert.deepEqual(invokeCalls.map((c) => c.cmd), ['memory_episodes']);
  assert.ok(listenCalls.includes('memory-event'));
  assert.equal(rows().length, 0, 'no demo rows in real mode');
});

test('the row affordance is the stroked arrow, not a text chevron', async () => {
  await memory.start();
  memory.ingestMemory(frame([episode()]));

  const row = rows()[0];
  const go = byClass(row, 'go')[0];
  const svg = byTag(go, 'svg')[0];
  assert.ok(svg, 'an svg arrow is rendered');
  assert.equal(svg.getAttribute('width'), '14');
  assert.equal(svg.getAttribute('stroke'), 'currentColor');
  const path = byTag(svg, 'path')[0];
  assert.match(path.getAttribute('d'), /10\.5 8/, 'the mockup arrow path');
  assert.doesNotMatch(go.textContent ?? '', /›/, 'no text chevron');
});

test('the theme toggle persists and relabels in place', async () => {
  await memory.start();
  el('theme-toggle').emit('click', {});
  assert.equal(dom.document.documentElement.dataset.theme, 'light');
  assert.equal(el('theme-label').textContent, 'Dark');
  assert.equal(globalThis.localStorage.getItem('thera-theme'), 'light');

  el('theme-toggle').emit('click', {});
  assert.equal(dom.document.documentElement.dataset.theme, 'dark');
  assert.equal(el('theme-label').textContent, 'Light');
  assert.equal(globalThis.localStorage.getItem('thera-theme'), 'dark');
});
