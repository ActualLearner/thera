import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  CHAT_KINDS,
  CHAT_LIMIT,
  appendRecord,
  chatById,
  initialChat,
  normalizeRecord,
  recordLine,
} from '../src/hud/chat.js';
import { DEMO_EVENTS } from '../src/hud/demo.js';

function transcript(over = {}) {
  return { id: 'r1', timestamp: 10.5, kind: 'transcript', text: 'open youtube', ...over };
}

function plan(over = {}) {
  return {
    id: 'r2',
    timestamp: 11,
    kind: 'plan',
    rationale: 'open the browser',
    confidence: 0.9,
    steps: [{ tool: 'xdg-open', args: { target: 'https://youtube.com' } }],
    ...over,
  };
}

function action(over = {}) {
  return {
    id: 'r3',
    timestamp: 12,
    kind: 'action',
    step_index: 1,
    step_total: 2,
    step: { tool: 'xdg-open', args: { target: 'https://youtube.com' } },
    ok: true,
    exit_code: 0,
    stdout: '',
    stderr: '',
    reason: null,
    ...over,
  };
}

function verdict(over = {}) {
  return {
    id: 'r4',
    timestamp: 13,
    kind: 'verdict',
    succeeded: true,
    detail: null,
    ...over,
  };
}

test('initial chat is empty', () => {
  assert.deepEqual(initialChat(), []);
});

test('every record kind has a canonical wire value', () => {
  assert.deepEqual(Object.values(CHAT_KINDS).sort(), [
    'action',
    'plan',
    'transcript',
    'verdict',
    'vision',
  ]);
});

test('a transcript record normalizes its payload', () => {
  assert.deepEqual(normalizeRecord(transcript()), {
    id: 'r1',
    timestamp: 10.5,
    kind: 'transcript',
    text: 'open youtube',
  });
});

test('a plan record keeps structured steps and numeric confidence', () => {
  assert.deepEqual(normalizeRecord(plan()), {
    id: 'r2',
    timestamp: 11,
    kind: 'plan',
    rationale: 'open the browser',
    confidence: 0.9,
    steps: [{ tool: 'xdg-open', args: { target: 'https://youtube.com' } }],
  });
});

test('an action record normalizes the completed step outcome', () => {
  assert.deepEqual(
    normalizeRecord(
      action({ step_index: 2, ok: false, exit_code: 3, stderr: 'nope', reason: 'denied_by_policy' }),
    ),
    {
      id: 'r3',
      timestamp: 12,
      kind: 'action',
      stepIndex: 2,
      stepTotal: 2,
      tool: 'xdg-open',
      args: { target: 'https://youtube.com' },
      ok: false,
      exitCode: 3,
      stdout: '',
      stderr: 'nope',
      reason: 'denied_by_policy',
    },
  );
});

test('a verdict record normalizes success and the honest detail', () => {
  assert.deepEqual(normalizeRecord(verdict({ succeeded: false, detail: 'planner down' })), {
    id: 'r4',
    timestamp: 13,
    kind: 'verdict',
    succeeded: false,
    detail: 'planner down',
  });
});

test('addressability is required: id, timestamp and known kind', () => {
  assert.throws(() => normalizeRecord(transcript({ id: '' })), /id/i);
  assert.throws(() => normalizeRecord(transcript({ id: 7 })), /id/i);
  assert.throws(() => normalizeRecord(transcript({ timestamp: 'now' })), /timestamp/i);
  assert.throws(() => normalizeRecord(transcript({ timestamp: Infinity })), /timestamp/i);
  assert.throws(() => normalizeRecord(transcript({ kind: 'feedback' })), /kind/i);
  assert.throws(() => normalizeRecord(null), /object/i);
  assert.throws(() => normalizeRecord([]), /object/i);
});

test('missing payload data degrades to placeholders, never invented content', () => {
  const planRecord = normalizeRecord({ id: 'p', timestamp: 1, kind: 'plan' });
  assert.equal(planRecord.rationale, null);
  assert.equal(planRecord.confidence, null);
  assert.equal(planRecord.steps, null);

  const actionRecord = normalizeRecord({ id: 'a', timestamp: 2, kind: 'action' });
  assert.equal(actionRecord.stepIndex, null);
  assert.equal(actionRecord.stepTotal, null);
  assert.equal(actionRecord.tool, null);
  assert.equal(actionRecord.args, null);
  assert.equal(actionRecord.ok, null);
  assert.equal(actionRecord.exitCode, null);
  assert.equal(actionRecord.reason, null);

  const verdictRecord = normalizeRecord({ id: 'v', timestamp: 3, kind: 'verdict' });
  assert.equal(verdictRecord.succeeded, null);
  assert.equal(verdictRecord.detail, null);
});

test('appendRecord is pure, ordered and capped at the newest CHAT_LIMIT records', () => {
  const first = appendRecord(initialChat(), transcript({ id: 'a' }));
  assert.equal(first.length, 1);
  assert.deepEqual(initialChat(), [], 'input is not mutated');

  let records = initialChat();
  for (let i = 0; i < CHAT_LIMIT + 5; i++) {
    records = appendRecord(records, transcript({ id: `r${i}` }));
  }
  assert.equal(records.length, CHAT_LIMIT);
  assert.equal(records[0].id, 'r5');
  assert.equal(records[records.length - 1].id, `r${CHAT_LIMIT + 4}`);
});

test('chatById addresses one record for a future correction surface', () => {
  const records = [normalizeRecord(transcript()), normalizeRecord(verdict())];
  assert.equal(chatById(records, 'r1').kind, 'transcript');
  assert.equal(chatById(records, 'r4').kind, 'verdict');
  assert.equal(chatById(records, 'missing'), null);
});

test('recordLine renders transcript, plan, action and verdict without rules logic', () => {
  assert.deepEqual(recordLine(normalizeRecord(transcript())), {
    label: 'You',
    text: '“open youtube”',
  });

  assert.deepEqual(recordLine(normalizeRecord(plan())), {
    label: 'Thera',
    text: 'open the browser · 1 step · confidence 0.90',
  });

  assert.deepEqual(recordLine(normalizeRecord(action())), {
    label: 'Step 1/2',
    text: 'xdg-open · ok',
  });

  assert.deepEqual(
    recordLine(normalizeRecord(action({ ok: false, exit_code: 3, stderr: 'nope' }))),
    { label: 'Step 1/2', text: 'xdg-open · exit 3 · nope' },
  );

  assert.deepEqual(recordLine(normalizeRecord(verdict())), {
    label: 'Done',
    text: 'completed',
  });
  assert.deepEqual(recordLine(normalizeRecord(verdict({ succeeded: false, detail: 'planner down' }))), {
    label: 'Stopped',
    text: 'planner down',
  });
});

test('recordLine uses honest placeholders for incomplete records', () => {
  assert.equal(
    recordLine(normalizeRecord({ id: 'p', timestamp: 1, kind: 'plan' })).text,
    '(no rationale recorded) · steps unavailable · confidence unavailable',
  );
  assert.equal(
    recordLine(normalizeRecord({ id: 'a', timestamp: 2, kind: 'action' })).text,
    'unknown tool · outcome unavailable',
  );
  assert.equal(
    recordLine(normalizeRecord({ id: 'v', timestamp: 3, kind: 'verdict' })).text,
    'outcome unavailable',
  );
});

test('demo chat frames are well-formed records for the chat panel', () => {
  const frames = DEMO_EVENTS.filter((event) => event.chat);
  assert.ok(frames.length >= 4, 'demo should exercise transcript, plan, action and verdict');
  const records = frames.map((frame) => normalizeRecord(frame.chat));
  assert.deepEqual(records.map((record) => record.kind), [
    'transcript',
    'plan',
    'action',
    'action',
    'action',
    'verdict',
    'transcript',
    'plan',
    'action',
  ]);
  for (const record of records) {
    assert.ok(record.id.length > 0);
    assert.ok(record.timestamp > 0);
  }
});
