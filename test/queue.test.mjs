import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  QUEUE_LIMIT,
  emptyQueue,
  enqueue,
  cancelGoal,
  snapshot,
} from '../src/hud/queue.js';

test('empty queue starts empty and never funds null items', () => {
  const q = emptyQueue();
  assert.deepEqual(q.goals, []);
});

test('enqueue appends FIFO with stable ids and is capped', () => {
  let q = emptyQueue();
  for (let i = 0; i < QUEUE_LIMIT + 2; i++) {
    q = enqueue(q, `goal ${i}`);
  }
  assert.equal(q.goals.length, QUEUE_LIMIT, 'queue must cap at QUEUE_LIMIT');
  // The first five goals stay; a full queue refuses the extra two (the
  // backend-side snapshot remains the source of truth).
  assert.deepEqual(q.goals, [
    { id: 'q1', goal: 'goal 0' },
    { id: 'q2', goal: 'goal 1' },
    { id: 'q3', goal: 'goal 2' },
    { id: 'q4', goal: 'goal 3' },
    { id: 'q5', goal: 'goal 4' },
  ]);
});

test('enqueue on a full queue still advances the id counter', () => {
  let q = emptyQueue();
  for (let i = 0; i < QUEUE_LIMIT; i++) q = enqueue(q, `goal ${i}`);
  assert.equal(q.seq, QUEUE_LIMIT);
  q = enqueue(q, 'extra');
  // Refused, but the counter advanced: no id is ever reused.
  assert.deepEqual(q.goals.map((g) => g.goal), ['goal 0','goal 1','goal 2','goal 3','goal 4']);
  assert.equal(q.seq, QUEUE_LIMIT + 1);
});

test('enqueue is pure', () => {
  const q = { seq: 0, goals: [] };
  const q2 = enqueue(q, 'do the thing');
  assert.deepEqual(q.goals, []);
  assert.deepEqual(q2.goals, [{ id: 'q1', goal: 'do the thing' }]);
});

test('blank goals are rejected, never shown to the user', () => {
  assert.throws(() => enqueue(emptyQueue(), ''), /goal/i);
  assert.throws(() => enqueue(emptyQueue(), '   '), /goal/i);
  assert.throws(() => enqueue(emptyQueue(), 42), /goal/i);
  assert.throws(() => enqueue(emptyQueue(), null), /goal/i);
});

test('cancelGoal removes by id without leaving gaps in ids', () => {
  let q = enqueue(enqueue(enqueue(emptyQueue(), 'a'), 'b'), 'c');
  q = cancelGoal(q, 'q2');
  assert.deepEqual(q.goals, [
    { id: 'q1', goal: 'a' },
    { id: 'q3', goal: 'c' },
  ]);
  // Cancelling an unknown id is a no-op, best-effort, not an error.
  const stable = cancelGoal(q, 'missing');
  assert.deepEqual(stable, q);
});

test('cancelGoal accepts the found item with empty goals quietly', () => {
  const q = cancelGoal(emptyQueue(), 'q1');
  assert.deepEqual(q.goals, []);
});

test('snapshot replaces the whole list from the backend', () => {
  let q = enqueue(enqueue(emptyQueue(), 'stale one'), 'stale two');
  q = snapshot(q, [
    { id: 'b1', goal: 'a goal' },
    { id: 'b2', goal: 'another goal' },
  ]);
  // Backend ids pass through verbatim — cancels echo them back, the shell
  // never invents ids.
  assert.deepEqual(q.goals, [
    { id: 'b1', goal: 'a goal' },
    { id: 'b2', goal: 'another goal' },
  ]);
  // The HUD-local counter only advances for HUD-generated ids (demo strings).
  assert.equal(q.seq, 2);
  // A null from a malformed frame keeps the current state (best-effort).
  const q2 = snapshot(q, null);
  assert.deepEqual(q2, q);
});

test('snapshot items without a usable id or goal are dropped', () => {
  const q = snapshot(emptyQueue(), [
    { id: 'b1', goal: 'real goal' },
    { id: '', goal: 'no id' },
    { goal: 'no id either' },
    { id: 'b2', goal: '   ' },
    null,
  ]);
  assert.deepEqual(q.goals, [{ id: 'b1', goal: 'real goal' }]);
});

test('snapshot blank items are skipped, not crashed on', () => {
  const q = snapshot(emptyQueue(), ['real goal', '', '  ', null]);
  assert.deepEqual(q.goals, [{ id: 'q1', goal: 'real goal' }]);
});

test('mixed string and object snapshot behaves deterministically', () => {
  // Demo strings get HUD-local ids starting at the next counter value.
  const q = snapshot({ seq: 4, goals: [] }, [
    'someone typed me somewhere',
    { id: 'b9', goal: 'real backend goal' },
  ]);
  assert.deepEqual(q.goals, [
    { id: 'q5', goal: 'someone typed me somewhere' },
    { id: 'b9', goal: 'real backend goal' },
  ]);
});
