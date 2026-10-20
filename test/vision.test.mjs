/**
 * HUD vision indicator/popup + the `vision` chat record (ticket 14).
 *
 * The HUD is render-only here: the backend gate decides whether vision is
 * allowed, and these tests pin that the front-end displays the decision it is
 * given without inventing one.
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  VISION_KIND,
  initialVision,
  latestVision,
  renderVision,
  shouldShowPopup,
} from '../src/hud/vision.js';
import {
  CHAT_KINDS,
  appendRecord,
  normalizeRecord,
  recordLine,
} from '../src/hud/chat.js';

const visionRecord = (overrides = {}) => ({
  id: 'v1',
  timestamp: 1_000,
  kind: 'vision',
  active: true,
  message: 'Vision is looking at the screen.',
  reason: null,
  app: null,
  popup: false,
  target: 'Save button',
  ...overrides,
});

test('initial vision state is inactive and carries no claim', () => {
  assert.deepEqual(initialVision(), {
    active: false,
    reason: null,
    message: null,
    app: null,
    popup: false,
    target: null,
  });
});

test('latestVision is inactive when the stream has no vision record', () => {
  assert.deepEqual(latestVision([]), initialVision());
  assert.deepEqual(
    latestVision([
      { id: 't1', timestamp: 1, kind: 'transcript', text: 'open it' },
    ]),
    initialVision(),
  );
});

test('latestVision takes the newest vision record and ignores later other kinds', () => {
  const records = [
    visionRecord({ id: 'v1', active: true, message: 'looking' }),
    { id: 't1', timestamp: 1_001, kind: 'transcript', text: 'click save' },
    visionRecord({ id: 'v2', active: false, message: 'done' }),
    { id: 'v1', timestamp: 1_002, kind: 'verdict', succeeded: true },
  ];

  const state = latestVision(records);

  assert.equal(state.active, false);
  assert.equal(state.message, 'done');
});

test('latestVision normalizes a partial record without inventing fields', () => {
  const state = latestVision([
    { id: 'v1', timestamp: 1, kind: VISION_KIND, active: false },
  ]);

  assert.deepEqual(state, {
    active: false,
    reason: null,
    message: null,
    app: null,
    popup: false,
    target: null,
  });
});

test('a vision record without a boolean active flag is not a state change', () => {
  const state = latestVision([
    visionRecord({ id: 'v1', active: true }),
    { id: 'v2', timestamp: 1_001, kind: 'vision', active: 'yes' },
  ]);

  assert.equal(state.active, true);
});

test('the popup only shows for an inactive, disabled-vision record that opts in', () => {
  assert.equal(
    shouldShowPopup(
      initialVision(),
    ),
    false,
  );
  assert.equal(
    shouldShowPopup({
      active: false,
      reason: 'vision_disabled',
      popup: true,
    }),
    true,
  );
  assert.equal(
    shouldShowPopup({
      active: false,
      reason: 'vision_disabled',
      popup: false,
    }),
    false,
  );
  assert.equal(
    shouldShowPopup({
      active: false,
      reason: 'not_needed',
      popup: true,
    }),
    false,
  );
  assert.equal(
    shouldShowPopup({
      active: true,
      reason: null,
      popup: true,
    }),
    false,
  );
});

test('chat.js accepts the vision record kind and keeps its payload', () => {
  const record = normalizeRecord(visionRecord({ popup: true }));

  assert.equal(record.kind, CHAT_KINDS.VISION);
  assert.equal(record.active, true);
  assert.equal(record.popup, true);
  assert.equal(record.target, 'Save button');
});

test('chat.js keeps a vision record with missing payload fields', () => {
  const record = normalizeRecord({ id: 'v1', timestamp: 1, kind: 'vision' });

  assert.equal(record.active, null);
  assert.equal(record.message, null);
  assert.equal(record.popup, null);
  assert.equal(recordLine(record).text, 'state unavailable');
});

test('recordLine renders an active vision row as looking, not as a verdict', () => {
  const { label, text } = recordLine(
    normalizeRecord(visionRecord({ message: '👁 Vision is active.' })),
  );

  assert.equal(label, 'Vision');
  assert.equal(text, '👁 Vision is active.');
});

test('recordLine renders a blocked vision row with the honest message', () => {
  const { label, text } = recordLine(
    normalizeRecord(
      visionRecord({
        active: false,
        reason: 'vision_disabled',
        message: "The app 'figma' is a canvas app.",
      }),
    ),
  );

  assert.equal(label, 'Vision');
  assert.equal(text, "The app 'figma' is a canvas app.");
});

test('appendRecord keeps a vision record in the chat stream', () => {
  const records = appendRecord([], visionRecord());

  assert.equal(records.length, 1);
  assert.equal(records[0].kind, 'vision');
});

/**
 * The smallest DOM the renderer touches. Deliberately not jsdom: the HUD has
 * no DOM test dependency, and this pins the real render path's contract
 * (which elements it creates and what it toggles).
 */
function fakeDocument() {
  const make = (tag) => ({
    tag,
    id: '',
    className: '',
    hidden: false,
    textContent: '',
    dataset: {},
    children: [],
    attributes: {},
    handlers: {},
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    append(...nodes) {
      this.children.push(...nodes);
    },
    addEventListener(type, handler) {
      this.handlers[type] = handler;
    },
    insertAdjacentElement() {},
  });

  const header = make('header');
  const footer = make('footer');
  const hud = make('main');
  hud.querySelector = (selector) => {
    if (selector === '.hud__header') return header;
    if (selector === '.hud__footer') return footer;
    return null;
  };

  const doc = {
    inserted: [],
    createElement: make,
    getElementById: (id) => (id === 'hud' ? hud : null),
  };
  header.insertAdjacentElement = (_position, node) => doc.inserted.push(node);
  footer.insertAdjacentElement = (_position, node) => doc.inserted.push(node);
  return doc;
}

test('renderVision shows the indicator only while active', () => {
  const doc = fakeDocument();

  assert.equal(
    renderVision(
      {
        active: true,
        reason: null,
        message: null,
        app: null,
        popup: false,
        target: 'Save',
      },
      doc,
    ),
    true,
  );
  const [indicator, popup] = doc.inserted;
  assert.equal(indicator.textContent, '👁 Vision');
  assert.equal(indicator.hidden, false);
  assert.equal(popup.hidden, true);

  renderVision(initialVision(), doc);
  assert.equal(indicator.hidden, true);
});

test('renderVision raises the popup only with backend opt-in and re-raises on a new message', () => {
  const doc = fakeDocument();
  const blocked = {
    active: false,
    reason: 'vision_disabled',
    message: "The app 'figma' is a canvas app.",
    app: 'figma',
    popup: true,
    target: 'canvas',
  };

  renderVision(blocked, doc);
  const [, popup] = doc.inserted;
  const [message, dismiss] = popup.children;
  assert.equal(popup.hidden, false);
  assert.equal(message.textContent, blocked.message);

  dismiss.handlers.click();
  assert.equal(popup.hidden, true);

  renderVision(blocked, doc);
  assert.equal(popup.hidden, true, 'the same dismissed notice must not nag');

  renderVision({ ...blocked, message: 'A new reason.' }, doc);
  assert.equal(popup.hidden, false);
  assert.equal(message.textContent, 'A new reason.');

  renderVision({ ...blocked, popup: false }, doc);
  assert.equal(popup.hidden, true);
});
