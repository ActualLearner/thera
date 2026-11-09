import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 29: the chip view model. Pure logic only — the DOM wiring is covered
// in chip.test.mjs and the window math in src-tauri/src/chip.rs.

import {
  CHIP_STATES,
  chipPresentation,
  errorText,
  initialChip,
  reduceChip,
  resizeFailure,
  sendFailure,
  shortcutHint,
  shortcutNote,
} from '../src/hud/chip-view.js';
import { demoConfig, demoEvent } from '../src/hud/chip-demo.js';

test('the chip starts idle: no frame has been heard yet', () => {
  const chip = initialChip();
  assert.equal(chip.state, CHIP_STATES.IDLE);
  assert.equal(chip.goal, null);
  const view = chipPresentation(chip);
  assert.equal(view.label, null);
  assert.equal(view.bars, true);
  assert.equal(view.spinner, false);
});

test('listening comes only from a listening frame', () => {
  const chip = reduceChip(initialChip(), { state: 'listening' });
  assert.equal(chip.state, CHIP_STATES.LISTENING);
  const view = chipPresentation(chip);
  assert.equal(view.label, 'listening');
  assert.equal(view.bars, true);
  assert.equal(view.spinner, false);
});

test('executing with no real transcript says working, not a invented goal', () => {
  const chip = reduceChip(initialChip(), { state: 'executing', step_index: 1, step_total: 3 });
  assert.equal(chip.state, CHIP_STATES.EXECUTING);
  const view = chipPresentation(chip);
  assert.equal(view.label, 'working');
  assert.equal(view.spinner, true);
  assert.equal(view.bars, false);
});

test('an executing frame with a real transcript names the goal', () => {
  const chip = reduceChip(initialChip(), {
    state: 'executing',
    transcript: 'summarise the article open in Chrome',
  });
  assert.equal(chip.state, CHIP_STATES.GOAL);
  assert.equal(chipPresentation(chip).label, 'summarise the article open in Chrome');
});

test('trying_again is executing, and keeps the last real transcript', () => {
  let chip = reduceChip(initialChip(), { state: 'executing', transcript: 'open the report' });
  chip = reduceChip(chip, { state: 'trying_again', step_index: 2, step_total: 3 });
  assert.equal(chip.state, CHIP_STATES.GOAL);
  assert.equal(chip.goal, 'open the report');
});

test('an empty or whitespace transcript never becomes a goal', () => {
  let chip = reduceChip(initialChip(), { state: 'executing', transcript: '   ' });
  assert.equal(chip.state, CHIP_STATES.EXECUTING);
  assert.equal(chip.goal, null);
  chip = reduceChip(chip, { state: 'executing', transcript: 'real words' });
  chip = reduceChip(chip, { state: 'executing', transcript: '' });
  assert.equal(chip.goal, 'real words');
});

test('stopped and done return to idle, dropping the label but keeping history', () => {
  let chip = reduceChip(initialChip(), { state: 'executing', transcript: 'open the report' });
  chip = reduceChip(chip, { state: 'done' });
  assert.equal(chip.state, CHIP_STATES.IDLE);
  assert.equal(chip.goal, 'open the report');
  assert.equal(chipPresentation(chip).label, null);
});

test('unknown or malformed frames are ignored, never mapped to a state', () => {
  const chip = reduceChip(initialChip(), { state: 'listening' });
  assert.deepEqual(reduceChip(chip, { state: 'future_state' }), chip);
  assert.deepEqual(reduceChip(chip, { transcript: 'no state' }), chip);
  assert.deepEqual(reduceChip(chip, null), chip);
  assert.deepEqual(reduceChip(chip, undefined), chip);
});

test('the accelerator hint exists only when registration really succeeded', () => {
  assert.equal(shortcutHint(null), null);
  assert.equal(shortcutHint({ registered: false, accelerator: 'Ctrl+Space', reason: 'taken' }), null);
  assert.equal(
    shortcutHint({ registered: true, accelerator: 'Ctrl+Space', reason: null }),
    'Ctrl+Space',
  );
});

test('a refused accelerator names the platform reason and never the hint', () => {
  assert.equal(
    shortcutNote({ registered: false, accelerator: 'Ctrl+Space', reason: 'already in use' }),
    'Ctrl+Space is not available — already in use. Click the pill instead.',
  );
  assert.equal(
    shortcutNote({ registered: false, accelerator: 'Ctrl+Space', reason: null }),
    'Ctrl+Space is not available — the platform refused it without a reason. Click the pill instead.',
  );
  assert.equal(shortcutNote({ registered: true, accelerator: 'Ctrl+Space', reason: null }), null);
});

test('send and resize failures say what did not happen', () => {
  assert.equal(sendFailure('Agent Backend is not running: goal not sent'), 'Not sent — Agent Backend is not running: goal not sent');
  assert.equal(sendFailure(new Error('boom')), 'Not sent — boom');
  assert.equal(sendFailure(null), 'Not sent — the Desktop Shell gave no reason');
  assert.match(resizeFailure('no monitor'), /^Composer could not open — no monitor$/);
  assert.equal(errorText({ message: 'x' }), 'x');
});

test('demo hooks map every approved state and the open composer', () => {
  assert.deepEqual(demoConfig('?demo=1'), {
    enabled: true,
    state: 'idle',
    composerOpen: false,
  });
  assert.equal(demoConfig('?demo=1&state=goal&composer=open').state, 'goal');
  assert.equal(demoConfig('?demo=1&state=goal&composer=open').composerOpen, true);
  assert.equal(demoConfig('?demo=0&state=goal').enabled, false);
  assert.equal(demoConfig('?demo=1&state=nonsense').state, 'idle');
});

test('demo idle has no frame; the other states are real contract shapes', () => {
  assert.equal(demoEvent('idle'), null);
  assert.deepEqual(demoEvent('listening'), { state: 'listening' });
  assert.equal(demoEvent('executing').state, 'executing');
  assert.equal(demoEvent('goal').transcript, 'summarise the article open in Chrome');
});
