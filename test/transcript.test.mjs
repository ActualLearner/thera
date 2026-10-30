import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  buildTurns,
  formatArgs,
  actionOutcome,
  turnTitle,
} from '../src/hud/transcript.js';

/** A committed transcript record. */
function goal(id, text, timestamp = 1) {
  return { id, timestamp, kind: 'transcript', text };
}

function plan(id, steps, timestamp = 1.1) {
  return { id, timestamp, kind: 'plan', rationale: 'r', confidence: 0.9, steps };
}

function action(id, stepIndex, stepTotal, tool, ok, extra = {}) {
  return {
    id,
    timestamp: 1.2,
    kind: 'action',
    stepIndex,
    stepTotal,
    tool,
    args: extra.args ?? null,
    ok,
    exitCode: extra.exitCode ?? null,
    stdout: '',
    stderr: extra.stderr ?? '',
    reason: extra.reason ?? null,
  };
}

function verdict(id, succeeded, detail = null) {
  return { id, timestamp: 2, kind: 'verdict', succeeded, detail };
}

const view = (over = {}) => ({
  state: 'listening',
  transcript: null,
  stepIndex: null,
  stepTotal: null,
  ...over,
});

test('no records → no turns', () => {
  assert.deepEqual(buildTurns([], view()), []);
});

test('one goal, plan, actions and a success verdict → one done turn', () => {
  const turns = buildTurns(
    [
      goal('t1', 'open Firefox'),
      plan('p1', [{ tool: 'xdg-open', args: { target: 'firefox' } }]),
      action('a1', 1, 1, 'xdg-open', true),
      verdict('v1', true, 'opened'),
    ],
    view(),
  );
  assert.equal(turns.length, 1);
  const [turn] = turns;
  assert.equal(turn.goal, 'open Firefox');
  assert.equal(turn.status, 'done');
  assert.equal(turn.stepTotal, 1);
  assert.equal(turn.actions.length, 1);
  assert.equal(turn.verdict.detail, 'opened');
  assert.equal(turn.provisional, false);
});

test('a failure verdict → stopped, and the detail is kept', () => {
  const turns = buildTurns(
    [goal('t1', 'email Sara'), verdict('v1', false, 'no mail binary')],
    view(),
  );
  assert.equal(turns[0].status, 'stopped');
  assert.equal(turns[0].verdict.detail, 'no mail binary');
});

test('no verdict while executing → running at the current step', () => {
  const turns = buildTurns(
    [goal('t1', 'open Chrome'), plan('p1', [{}, {}, {}]), action('a1', 1, 3, 'wmctrl', true)],
    view({ state: 'executing', stepIndex: 2, stepTotal: 3 }),
  );
  assert.equal(turns[0].status, 'running');
  assert.equal(turns[0].runningStep, 2);
  assert.equal(turns[0].stepTotal, 3);
});

test('a step that already has an action is not the running step', () => {
  const turns = buildTurns(
    [goal('t1', 'open Chrome'), action('a1', 2, 3, 'wmctrl', true)],
    view({ state: 'executing', stepIndex: 2, stepTotal: 3 }),
  );
  assert.equal(turns[0].runningStep, null);
});

test('no verdict while stopped → stopped, never a guessed success', () => {
  const turns = buildTurns([goal('t1', 'open Chrome')], view({ state: 'stopped' }));
  assert.equal(turns[0].status, 'stopped');
});

test('done state without a verdict stays unknown', () => {
  const turns = buildTurns([goal('t1', 'open Chrome')], view({ state: 'done' }));
  assert.equal(turns[0].status, 'unknown');
});

test('a new partial transcript becomes a provisional turn', () => {
  const turns = buildTurns(
    [goal('t1', 'open Firefox'), verdict('v1', true)],
    view({ transcript: 'open the browser and go to the—' }),
  );
  assert.equal(turns.length, 2);
  assert.equal(turns[1].provisional, true);
  assert.equal(turns[1].status, 'partial');
  assert.equal(turns[1].goal, 'open the browser and go to the—');
});

test('the last committed goal is not repeated as a partial', () => {
  const turns = buildTurns(
    [goal('t1', 'open Firefox'), verdict('v1', true)],
    view({ transcript: 'open Firefox' }),
  );
  assert.equal(turns.length, 1);
});

test('two goals → two turns, records attach to the latest', () => {
  const turns = buildTurns(
    [goal('t1', 'first'), goal('t2', 'second'), verdict('v2', true)],
    view(),
  );
  assert.equal(turns.length, 2);
  assert.equal(turns[0].goal, 'first');
  assert.equal(turns[0].verdict, null);
  assert.equal(turns[1].goal, 'second');
  assert.equal(turns[1].verdict.id, 'v2');
});

test('records before any transcript still render, with no invented goal', () => {
  const turns = buildTurns([action('a1', 1, 1, 'wmctrl', true)], view());
  assert.equal(turns.length, 1);
  assert.equal(turns[0].goal, null);
  assert.equal(turns[0].status, 'unknown');
});

test('a transcript with no text is kept and labelled, not dropped', () => {
  const turns = buildTurns([goal('t1', null)], view());
  assert.equal(turns.length, 1);
  assert.equal(turns[0].goal, null);
});

test('step total falls back to the action record', () => {
  const turns = buildTurns([goal('t1', 'x'), action('a1', 1, 4, 'bash', true)], view());
  assert.equal(turns[0].stepTotal, 4);
});

test('vision records attach to the current turn', () => {
  const vision = {
    id: 'vi1',
    timestamp: 1.3,
    kind: 'vision',
    active: true,
    message: 'Vision is active',
    reason: null,
    app: null,
    popup: null,
    target: null,
  };
  const turns = buildTurns([goal('t1', 'x'), vision], view());
  assert.equal(turns[0].vision.length, 1);
  assert.equal(turns[0].vision[0].message, 'Vision is active');
});

test('formatArgs prefers a command, then a target, then JSON', () => {
  assert.equal(formatArgs({ command: 'gsettings set x y' }), 'gsettings set x y');
  assert.equal(formatArgs({ target: 'firefox' }), 'firefox');
  assert.equal(formatArgs({ a: 1 }), '{"a":1}');
  assert.equal(formatArgs(null), '');
});

test('actionOutcome never invents a result', () => {
  assert.equal(actionOutcome({ ok: true }), 'ok');
  assert.equal(actionOutcome({ ok: false, reason: 'not found', exitCode: 127 }), 'not found');
  assert.equal(actionOutcome({ ok: false, exitCode: 127 }), 'exit 127');
  assert.equal(actionOutcome({ ok: false }), 'failed');
  assert.equal(actionOutcome({ ok: null }), 'outcome unavailable');
});

test('turnTitle counts real steps and never invents a duration', () => {
  const turns = buildTurns(
    [goal('t1', 'x'), action('a1', 1, 2, 'bash', true), action('a2', 2, 2, 'bash', true), verdict('v1', true)],
    view(),
  );
  assert.equal(turnTitle(turns[0]), 'Ran 2 steps');
  assert.equal(turnTitle({ ...turns[0], status: 'running', runningStep: 2, stepTotal: 2 }), 'Running · step 2 of 2');
  assert.equal(turnTitle({ ...turns[0], status: 'partial' }), 'partial · sentence not final');
  assert.equal(turnTitle({ ...turns[0], status: 'unknown' }), 'No verdict recorded');
});

// --- run-card steps -------------------------------------------------------
import { turnSteps } from '../src/hud/transcript.js';

test('executed actions become rows with an honest outcome', () => {
  const turns = buildTurns(
    [
      goal('t1', 'x'),
      plan('p1', [{ tool: 'bash', args: { command: 'echo one' } }, { tool: 'bash', args: { command: 'echo two' } }]),
      action('a1', 1, 2, 'bash', true, { args: { command: 'echo one' } }),
      action('a2', 2, 2, 'bash', false, { args: { command: 'echo two' }, reason: 'not found', exitCode: 127 }),
      verdict('v1', false, 'step two failed'),
    ],
    view(),
  );
  assert.deepEqual(
    turnSteps(turns[0]).map((s) => [s.index, s.tool, s.state, s.outcome]),
    [
      [1, 'bash', 'done', 'ok'],
      [2, 'bash', 'failed', 'not found'],
    ],
  );
});

test('a running turn marks the current plan step running and the rest not run', () => {
  const turns = buildTurns(
    [
      goal('t1', 'x'),
      plan('p1', [{ tool: 'a' }, { tool: 'b' }, { tool: 'c' }]),
      action('a1', 1, 3, 'a', true),
    ],
    view({ state: 'executing', stepIndex: 2, stepTotal: 3 }),
  );
  assert.deepEqual(
    turnSteps(turns[0]).map((s) => [s.index, s.state]),
    [
      [1, 'done'],
      [2, 'running'],
      [3, 'pending'],
    ],
  );
  assert.equal(turnSteps(turns[0])[2].outcome, 'not run');
});

test('a stopped turn keeps the unrun plan steps, labelled not run', () => {
  const turns = buildTurns(
    [goal('t1', 'x'), plan('p1', [{ tool: 'a' }, { tool: 'b' }]), action('a1', 1, 2, 'a', true)],
    view({ state: 'stopped' }),
  );
  assert.deepEqual(
    turnSteps(turns[0]).map((s) => [s.index, s.state, s.outcome]),
    [
      [1, 'done', 'ok'],
      [2, 'pending', 'not run'],
    ],
  );
});

test('a done turn shows only the steps it actually ran', () => {
  const turns = buildTurns(
    [
      goal('t1', 'x'),
      plan('p1', [{ tool: 'a' }, { tool: 'b' }, { tool: 'c' }]),
      action('a1', 1, 3, 'a', true),
      verdict('v1', true),
    ],
    view(),
  );
  assert.deepEqual(turnSteps(turns[0]).map((s) => s.index), [1]);
});

test('an action without a plan still renders, with its own index', () => {
  const turns = buildTurns([goal('t1', 'x'), action('a1', 2, 4, 'bash', true)], view());
  assert.deepEqual(
    turnSteps(turns[0]).map((s) => [s.index, s.tool, s.state]),
    [[2, 'bash', 'done']],
  );
});

test('an action without a stepIndex sorts after the plan and never suppresses a plan step', () => {
  const turns = buildTurns(
    [
      goal('t1', 'x'),
      plan('p1', [{ tool: 'a' }, { tool: 'b' }]),
      action('a1', null, 2, 'bash', true),
      action('a2', 1, 2, 'a', true),
    ],
    view({ state: 'executing', stepIndex: 1, stepTotal: 2 }),
  );
  assert.deepEqual(
    turnSteps(turns[0]).map((s) => [s.index, s.tool, s.state, s.outcome]),
    [
      [1, 'a', 'done', 'ok'],
      [2, 'b', 'pending', 'not run'],
      [3, 'bash', 'done', 'ok'],
    ],
  );
});

test('an unknown outcome is labelled, never guessed', () => {
  const turns = buildTurns([goal('t1', 'x'), action('a1', 1, 1, 'bash', null)], view());
  assert.equal(turnSteps(turns[0])[0].state, 'unknown');
  assert.equal(turnSteps(turns[0])[0].outcome, 'outcome unavailable');
});

test('an earlier turn keeps its own verdict when a later turn exists', () => {
  const turns = buildTurns(
    [
      goal('t1', 'first'),
      action('a1', 1, 1, 'bash', true),
      verdict('v1', true, 'first done'),
      goal('t2', 'second'),
      action('a2', 1, 1, 'bash', true),
      verdict('v2', false, 'second failed'),
    ],
    view(),
  );
  assert.equal(turns[0].status, 'done');
  assert.equal(turns[0].verdict.detail, 'first done');
  assert.equal(turns[1].status, 'stopped');
});

test('a stale transcript is not a partial once the turn is over', () => {
  const turns = buildTurns(
    [goal('t1', 'open Firefox'), verdict('v1', true)],
    view({ state: 'done', transcript: 'open Firefox' }),
  );
  assert.equal(turns.length, 1, 'done is not listening: no provisional turn');
});

test('an older transcript is not a partial while a newer turn runs', () => {
  const turns = buildTurns(
    [goal('t1', 'first'), verdict('v1', true), goal('t2', 'second')],
    view({ state: 'executing', stepIndex: 1, stepTotal: 1, transcript: 'first' }),
  );
  assert.equal(turns.length, 2);
  assert.equal(turns[1].status, 'running');
});
