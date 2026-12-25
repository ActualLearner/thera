import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  HudStates,
  STATE_PRESENTATION,
  LOG_LIMIT,
  initialView,
  normalizeEvent,
  reduce,
  reduceAll,
  renderLogLine,
  statusLine,
} from '../src/hud/reduce.js';
import { DEMO_EVENTS } from '../src/hud/demo.js';

/** A clock that advances deterministically so log timestamps are stable. */
function fixedClock(start = 1_000, step = 10) {
  let t = start;
  return () => (t += step);
}

test('initial view is idle listening with empty log', () => {
  const v = initialView();
  assert.equal(v.state, HudStates.LISTENING);
  assert.equal(v.transcript, null);
  assert.equal(v.stepIndex, null);
  assert.equal(v.stepTotal, null);
  assert.deepEqual(v.log, []);
  assert.deepEqual(v.deferred, []);
});

test('every HudState has presentation metadata', () => {
  for (const s of Object.values(HudStates)) {
    assert.ok(STATE_PRESENTATION[s], `missing presentation for ${s}`);
    assert.equal(typeof STATE_PRESENTATION[s].label, 'string');
  }
});

test('normalizeEvent rejects unknown/missing state', () => {
  assert.throws(() => normalizeEvent({}), /state/i);
  assert.throws(() => normalizeEvent({ state: 'sleeping' }), /state/i);
  assert.throws(() => normalizeEvent(null), /object/i);
  assert.throws(() => normalizeEvent('listening'), /object/i);
});

test('normalizeEvent drops unknown fields and coerces empties to null', () => {
  const ev = normalizeEvent({
    state: 'executing',
    transcript: '',
    step_index: 2,
    step_total: 3,
    detail: '',
    unexpected: 'ignored',
  });
  assert.deepEqual(ev, {
    state: 'executing',
    transcript: null,
    step_index: 2,
    step_total: 3,
    detail: null,
  });
});

test('reduce is pure — the input view is not mutated', () => {
  const before = initialView();
  const snapshot = structuredClone(before);
  reduce(before, { state: 'executing', step_index: 1, step_total: 2 });
  assert.deepEqual(before, snapshot);
});

test('state always follows the latest event', () => {
  let v = initialView();
  v = reduce(v, { state: 'listening', transcript: 'do a thing' });
  assert.equal(v.state, HudStates.LISTENING);
  v = reduce(v, { state: 'executing', step_index: 1, step_total: 2 });
  assert.equal(v.state, HudStates.EXECUTING);
  v = reduce(v, { state: 'trying_again' });
  assert.equal(v.state, HudStates.TRYING_AGAIN);
  v = reduce(v, { state: 'done' });
  assert.equal(v.state, HudStates.DONE);
});

test('step fields are sticky across events that omit them', () => {
  let v = initialView();
  v = reduce(v, { state: 'executing', step_index: 2, step_total: 5 });
  v = reduce(v, { state: 'trying_again', detail: 'replanning' });
  assert.equal(v.stepIndex, 2);
  assert.equal(v.stepTotal, 5);
  assert.equal(v.detail, 'replanning');
});

test('transcript is sticky — an executing event does not clear it', () => {
  let v = initialView();
  v = reduce(v, { state: 'listening', transcript: 'open youtube' });
  v = reduce(v, { state: 'executing', step_index: 1, step_total: 1 });
  assert.equal(v.transcript, 'open youtube');
});

test('a new executing sequence starting at step 1 clears stale counters', () => {
  let v = initialView();
  v = reduce(v, { state: 'executing', step_index: 3, step_total: 3 });
  v = reduce(v, { state: 'done' });
  // next goal begins
  v = reduce(v, { state: 'listening', transcript: 'second goal' });
  v = reduce(v, { state: 'executing', step_index: 1, step_total: 4 });
  assert.equal(v.stepIndex, 1);
  assert.equal(v.stepTotal, 4);
});

test('terminal states clear the step counter', () => {
  for (const terminal of ['done', 'stopped', 'listening']) {
    let v = initialView();
    v = reduce(v, { state: 'executing', step_index: 2, step_total: 3 });
    v = reduce(v, { state: terminal });
    assert.equal(v.stepIndex, null, `${terminal} should clear stepIndex`);
    assert.equal(v.stepTotal, null, `${terminal} should clear stepTotal`);
  }
});

test('each event appends exactly one log row, in order with increasing seq', () => {
  const clock = fixedClock();
  let v = initialView();
  v = reduce(v, { state: 'listening', transcript: 'hi' }, clock);
  v = reduce(v, { state: 'executing', step_index: 1, step_total: 2 }, clock);
  v = reduce(v, { state: 'done' }, clock);
  assert.equal(v.log.length, 3);
  assert.deepEqual(v.log.map((e) => e.seq), [1, 2, 3]);
  assert.deepEqual(v.log.map((e) => e.state), ['listening', 'executing', 'done']);
  assert.ok(v.log[0].at < v.log[2].at, 'timestamps increase with the clock');
});

test('log is capped at LOG_LIMIT, keeping the newest rows', () => {
  const clock = fixedClock();
  let v = initialView();
  for (let i = 0; i < LOG_LIMIT + 25; i++) {
    v = reduce(v, { state: 'executing', step_index: 1, step_total: 1, detail: `row ${i}` }, clock);
  }
  assert.equal(v.log.length, LOG_LIMIT);
  assert.match(v.log[v.log.length - 1].text, /row 224$/);
  assert.equal(v.log[v.log.length - 1].seq, LOG_LIMIT + 25);
});

test('renderLogLine quotes transcripts and appends step + detail', () => {
  const line = renderLogLine(
    normalizeEvent({ state: 'executing', step_index: 2, step_total: 3, detail: 'bash spotify' }),
  );
  assert.equal(line, 'Executing · step 2/3 · bash spotify');

  const withTranscript = renderLogLine(
    normalizeEvent({ state: 'listening', transcript: 'play my channel' }),
  );
  assert.equal(withTranscript, 'Listening · “play my channel”');
});

test('statusLine shows step progress only when both counters are present', () => {
  let v = reduce(initialView(), { state: 'executing', step_index: 2, step_total: 3 });
  assert.equal(statusLine(v), 'Executing · step 2/3');
  v = reduce(v, { state: 'done' });
  assert.equal(statusLine(v), 'Done');
});

test('the demo script reduces to the expected story end state', () => {
  const clock = fixedClock();
  const hudEvents = DEMO_EVENTS.filter((e) => !e.queue && !e.chat);
  const v = reduceAll(initialView(), hudEvents, clock);
  assert.equal(v.state, HudStates.EXECUTING, 'the drained goal is still running');
  assert.equal(v.stepIndex, 2, 'the second drained step is in flight');
  assert.equal(v.transcript, 'open Chrome to YouTube and play my channel');
  assert.deepEqual(
    v.log.map((e) => e.state),
    [
      'listening',
      'executing',
      'executing',
      'trying_again',
      'executing',
      'done',
      'executing',
      'executing',
    ],
  );
});

test('every demo event is a well-formed HudEvent, queue snapshot or chat record', () => {
  for (const ev of DEMO_EVENTS) {
    const { delayMs, ...raw } = ev;
    assert.ok(Number.isFinite(delayMs) && delayMs >= 0, 'delayMs is a non-negative number');
    if (raw.queue) continue; // queue frame: routed to queue.js, not reduce.js
    if (raw.chat) continue; // chat record: validated in chat.test.mjs
    assert.doesNotThrow(() => normalizeEvent(raw), `bad demo event: ${JSON.stringify(raw)}`);
  }
});

test('demo queue snapshots are well-formed {id, goal} frames', () => {
  const queueFrames = DEMO_EVENTS.filter((e) => e.queue);
  assert.ok(queueFrames.length >= 1, 'demo should exercise the Deferred Queue panel');
  for (const frame of queueFrames) {
    for (const item of frame.queue) {
      assert.equal(typeof item.id, 'string');
      assert.ok(item.id.length > 0, 'snapshot ids are non-empty');
      assert.equal(typeof item.goal, 'string');
      assert.ok(item.goal.trim().length > 0, 'snapshot goals are non-empty');
    }
  }
});

test('demo covers listening, executing(1/3), trying_again and done as required', () => {
  const states = DEMO_EVENTS.map((e) => e.state);
  assert.ok(states.includes('listening'));
  assert.ok(states.includes('trying_again'));
  assert.ok(states.includes('done'));
  const execSteps = DEMO_EVENTS.filter((e) => e.state === 'executing');
  assert.equal(execSteps[0].step_index, 1);
  assert.equal(execSteps[0].step_total, 3);
});
