import { test } from 'node:test';
import assert from 'node:assert/strict';

// Ticket 28: the first-run routing decision. The gate is a pure function over
// the Desktop Shell's `first_run_status` answer: open the first-run page only
// when the marker says "not completed". Anything unreadable fails open to the
// console — a broken status read must never trap the user on setup, and it
// must never be read as "completed" either.

import { shouldOpenFirstRun } from '../src/hud/first-run-gate.js';

const REDIRECT = './first-run.html';

test('a missing marker (completed:false) opens the first-run page', () => {
  const gate = shouldOpenFirstRun({ completed: false, path: '/home/you/.thera/first-run.json', reason: null });
  assert.deepEqual(gate, { open: true, redirect: REDIRECT, reason: null });
});

test('a present marker (completed:true) stays on the console', () => {
  const gate = shouldOpenFirstRun({ completed: true, path: '/home/you/.thera/first-run.json', reason: null });
  assert.equal(gate.open, false, 'second run must not be sent back to setup');
  assert.equal(gate.redirect, null);
});

test('an unreadable status fails open to the console, with the reason named', () => {
  for (const status of [null, undefined, 42, 'no', {}, { completed: 'yes' }, { completed: null }]) {
    const gate = shouldOpenFirstRun(status);
    assert.equal(gate.open, false, `status ${JSON.stringify(status)} must not redirect`);
    assert.equal(gate.redirect, null);
    assert.match(
      gate.reason ?? '',
      /first-run marker|unreadable|continue/i,
      'an unclear status is stated, not silently swallowed',
    );
  }
});

test('a status with a real reason (metadata/read error) fails open to the console', () => {
  // The Rust command answers completed:false WITH a reason when the marker
  // could not be read at all. That is not the honest "marker is missing"
  // case: failing open (no redirect) is the conservative side, and the
  // reason travels so the console log can carry it.
  const gate = shouldOpenFirstRun({
    completed: false,
    path: '/home/you/.thera/first-run.json',
    reason: 'could not read the first-run marker: permission denied',
  });
  assert.equal(gate.open, false, 'a failed read never redirects into setup');
  assert.equal(gate.redirect, null);
  assert.match(gate.reason, /permission denied/);
});
