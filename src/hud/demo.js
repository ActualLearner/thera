/**
 * Thera HUD — demo script.
 *
 * A canned event sequence used by demo mode so the HUD can be exercised in a
 * browser with no Agent Backend running. The shape of every event matches
 * `HudEvent` in backend/thera/contracts.py; the `queue` snapshots match the
 * provisional QueueSnapshot frames the shell forwards to the HUD.
 *
 * Sequence: listening → executing (1/3) → executing (2/3) → trying_again →
 * executing (3/3) → done, with two goals queued mid-flight; then four goals
 * are queued and the first drains as a running second turn, leaving the queue
 * full enough to exercise its three-row cap.
 */

/**
 * @typedef {object} CannedEvent
 * @property {import('./reduce.js').HudStateValue} state
 * @property {string} [transcript]
 * @property {number} [step_index]
 * @property {number} [step_total]
 * @property {string} [detail]
 * @property {string[]} [queue]   Deferred Queue snapshot (provisional frame)
 * @property {object} [chat]      One chat/audit record (ticket 15 frame)
 * @property {number} delayMs  How long to wait before emitting, for replay.
 */

const DEMO_TS = Date.now() / 1000;

/** @type {CannedEvent[]} */
export const DEMO_EVENTS = [
  {
    delayMs: 0,
    chat: {
      id: 'demo-1',
      timestamp: DEMO_TS,
      kind: 'transcript',
      text: 'open Chrome to YouTube and play my channel',
    },
  },
  {
    delayMs: 400,
    state: 'listening',
    transcript: 'open Chrome to YouTube and play my channel',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-2',
      timestamp: DEMO_TS + 0.1,
      kind: 'plan',
      rationale: 'Open the browser, then play the channel; retry with the app if the CLI is missing.',
      confidence: 0.91,
      steps: [
        { tool: 'xdg-open', args: { target: 'https://youtube.com/@mychannel' } },
        { tool: 'bash', args: { command: 'spotify' } },
        { tool: 'bash', args: { command: 'flatpak run com.spotify.Client' } },
      ],
    },
  },
  {
    delayMs: 600,
    state: 'executing',
    step_index: 1,
    step_total: 3,
    detail: 'xdg-open https://youtube.com/@mychannel',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-3',
      timestamp: DEMO_TS + 0.2,
      kind: 'action',
      step_index: 1,
      step_total: 3,
      step: { tool: 'xdg-open', args: { target: 'https://youtube.com/@mychannel' } },
      ok: true,
      exit_code: 0,
      stdout: '',
      stderr: '',
      reason: null,
    },
  },
  {
    delayMs: 700,
    state: 'executing',
    step_index: 2,
    step_total: 3,
    detail: 'bash spotify',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-4',
      timestamp: DEMO_TS + 0.3,
      kind: 'action',
      step_index: 2,
      step_total: 3,
      step: { tool: 'bash', args: { command: 'spotify' } },
      ok: false,
      exit_code: 127,
      stdout: '',
      stderr: 'spotify: command not found',
      reason: null,
    },
  },
  {
    delayMs: 200,
    queue: [{ id: 'b1', goal: "when you're done, open Gmail" }],
  },
  {
    delayMs: 700,
    state: 'trying_again',
    detail: 'spotify exited 127 (command not found) — Tier 2 is replanning',
  },
  {
    delayMs: 1100,
    state: 'executing',
    step_index: 3,
    step_total: 3,
    detail: 'bash flatpak run com.spotify.Client',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-5',
      timestamp: DEMO_TS + 0.4,
      kind: 'action',
      step_index: 3,
      step_total: 3,
      step: { tool: 'bash', args: { command: 'flatpak run com.spotify.Client' } },
      ok: true,
      exit_code: 0,
      stdout: '',
      stderr: '',
      reason: null,
    },
  },
  {
    delayMs: 200,
    queue: [
      { id: 'b1', goal: "when you're done, open Gmail" },
      { id: 'b2', goal: 'after that, mute notifications' },
    ],
  },
  {
    delayMs: 700,
    state: 'done',
    detail: 'All steps completed',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-6',
      timestamp: DEMO_TS + 0.5,
      kind: 'verdict',
      succeeded: true,
      detail: null,
    },
  },
  // The deferred queue drains after the first turn: the first queued goal
  // starts as the next turn while the rest stay queued (four rows exercise
  // the capped, scrolling queue in the dock).
  {
    delayMs: 500,
    queue: [
      { id: 'b2', goal: 'after that, mute notifications' },
      { id: 'b3', goal: 'set a timer for 20 minutes' },
      { id: 'b4', goal: 'dim the screen' },
      { id: 'b5', goal: 'play my focus mix' },
    ],
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-7',
      timestamp: DEMO_TS + 0.6,
      kind: 'transcript',
      text: "when you're done, open Gmail",
    },
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-8',
      timestamp: DEMO_TS + 0.65,
      kind: 'plan',
      rationale: 'Open Gmail, then leave it focused.',
      confidence: 0.88,
      steps: [
        { tool: 'xdg-open', args: { target: 'https://mail.google.com' } },
        { tool: 'wmctrl', args: { target: 'Chrome' } },
      ],
    },
  },
  {
    delayMs: 300,
    state: 'executing',
    step_index: 1,
    step_total: 2,
    detail: 'xdg-open https://mail.google.com',
  },
  {
    delayMs: 0,
    chat: {
      id: 'demo-9',
      timestamp: DEMO_TS + 0.7,
      kind: 'action',
      step_index: 1,
      step_total: 2,
      step: { tool: 'xdg-open', args: { target: 'https://mail.google.com' } },
      ok: true,
      exit_code: 0,
      stdout: '',
      stderr: '',
      reason: null,
    },
  },
  {
    delayMs: 400,
    state: 'executing',
    step_index: 2,
    step_total: 2,
    detail: 'wmctrl -a Chrome',
  },
];

/**
 * Replay the demo script, invoking `onEvent` for each canned event after its
 * delay. Returns a cancel function. Delays are compressed by `speed`.
 *
 * @param {(ev: CannedEvent) => void} onEvent
 * @param {{speed?: number, setTimeoutImpl?: typeof setTimeout}} [opts]
 * @returns {() => void}
 */
export function replayDemo(onEvent, opts = {}) {
  const speed = opts.speed ?? 1;
  const setT = opts.setTimeoutImpl ?? setTimeout;
  const timers = [];
  let elapsed = 0;
  for (const ev of DEMO_EVENTS) {
    elapsed += ev.delayMs / speed;
    timers.push(setT(() => onEvent(ev), elapsed));
  }
  return () => timers.forEach(clearTimeout);
}
