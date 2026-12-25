import { test } from 'node:test';
import assert from 'node:assert/strict';

// Written before src/hud/input.js existed (ticket 21 TDD): these pin the
// typed-goal input's state machine and goal normalization.
import {
  initialInput,
  reduceInput,
  canSend,
  normalizeGoal,
} from '../src/hud/input.js';

test('the input row starts inert: no bridge, no live sidecar', () => {
  const input = initialInput();
  assert.deepEqual(input, { bridge: false, live: false });
  assert.equal(canSend(input), false);
});

test('a bridge alone is not enough to send', () => {
  const input = reduceInput(initialInput(), 'bridge-found');
  assert.deepEqual(input, { bridge: true, live: false });
  assert.equal(canSend(input), false);
});

test('a live sidecar report enables sending only over a bridge', () => {
  const noBridge = reduceInput(initialInput(), 'sidecar-running');
  assert.deepEqual(noBridge, { bridge: false, live: false });
  assert.equal(canSend(noBridge), false, 'a sidecar report without a bridge must never enable the row');

  const live = reduceInput(reduceInput(initialInput(), 'bridge-found'), 'sidecar-running');
  assert.deepEqual(live, { bridge: true, live: true });
  assert.equal(canSend(live), true);
});

test('a sidecar-down report disables the row again', () => {
  const input = reduceInput(
    reduceInput(reduceInput(initialInput(), 'bridge-found'), 'sidecar-running'),
    'sidecar-down',
  );
  assert.deepEqual(input, { bridge: true, live: false });
  assert.equal(canSend(input), false);
});

test('reduceInput is pure: the previous state is never mutated', () => {
  const before = initialInput();
  reduceInput(before, 'bridge-found');
  reduceInput(before, 'sidecar-running');
  assert.deepEqual(before, { bridge: false, live: false });
});

test('an unknown input event throws: the event set is closed', () => {
  assert.throws(() => reduceInput(initialInput(), 'explode'), TypeError);
});

test('blank and non-string goals send nothing', () => {
  // Empty/whitespace-only sends do nothing (no fake frames, A3).
  assert.equal(normalizeGoal(''), null);
  assert.equal(normalizeGoal('   '), null);
  assert.equal(normalizeGoal('\t\n  '), null);
  assert.equal(normalizeGoal(null), null);
  assert.equal(normalizeGoal(42), null);
  assert.equal(normalizeGoal(undefined), null);
});

test('a typed goal is trimmed before it leaves the HUD', () => {
  assert.equal(normalizeGoal('  open Spotify after this  '), 'open Spotify after this');
  assert.equal(normalizeGoal('buy milk'), 'buy milk');
});

// The composer's primary action and hints follow the run (approved v3): the
// same control must not say Send while it queues.
import { composerMode } from '../src/hud/input.js';

test('a running turn offers Queue and the queue hint', () => {
  assert.deepEqual(composerMode(true), {
    label: 'Queue',
    placeholder: 'Queue a goal for after this turn…',
    enterHint: 'to queue',
    queueNote: 'runs after this turn',
    interruptHint: true,
  });
});

test('an idle turn offers Send and no interrupt hint', () => {
  assert.deepEqual(composerMode(false), {
    label: 'Send',
    placeholder: 'Type a goal…',
    enterHint: 'to send',
    queueNote: 'runs next',
    interruptHint: false,
  });
});
