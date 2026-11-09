/**
 * Thera — chip view model.
 *
 * Pure, dependency-free logic that turns the same `hud-event` stream the
 * console consumes into the chip's four visible states. Kept separate from
 * the DOM so `node --test` can import it directly.
 *
 *   idle       no real frame yet, or the last frame was stopped/done
 *   listening  the backend says it is listening
 *   executing  the backend is working and no real transcript is known yet
 *   goal       the backend is working and a real transcript names the goal
 *
 * The chip has no state source of its own. In particular it never starts in
 * `listening`, and `working` is only ever shown while a frame says so.
 */

/** States the chip can render. */
export const CHIP_STATES = Object.freeze({
  IDLE: 'idle',
  LISTENING: 'listening',
  EXECUTING: 'executing',
  GOAL: 'goal',
});

/** @typedef {'idle'|'listening'|'executing'|'goal'} ChipState */

/**
 * The pre-frame view: faint, no label, no claim about the microphone.
 * @returns {{state: ChipState, goal: string|null}}
 */
export function initialChip() {
  return { state: CHIP_STATES.IDLE, goal: null };
}

/**
 * Fold one `HudEvent` into the chip view.
 *
 * Only the frozen contract states are recognised. Anything else (a malformed
 * frame, a future state) leaves the view untouched rather than inventing a
 * state the backend did not send. The most recent real `transcript` is kept
 * so a later executing frame can name the goal.
 *
 * @param {{state: ChipState, goal: string|null}} chip
 * @param {{state?: string, transcript?: string|null}|null|undefined} event
 */
export function reduceChip(chip, event) {
  if (event === null || typeof event !== 'object') return chip;
  const state = typeof event.state === 'string' ? event.state : null;
  if (state === null) return chip;

  const transcript =
    typeof event.transcript === 'string' && event.transcript.trim().length > 0
      ? event.transcript.trim()
      : null;
  const goal = transcript ?? chip.goal;

  if (state === 'listening') {
    return { state: CHIP_STATES.LISTENING, goal };
  }
  if (state === 'executing' || state === 'trying_again') {
    return { state: goal === null ? CHIP_STATES.EXECUTING : CHIP_STATES.GOAL, goal };
  }
  if (state === 'stopped' || state === 'done') {
    return { state: CHIP_STATES.IDLE, goal };
  }
  return chip;
}

/**
 * What the pill draws for a view. The DOM applies this; nothing here touches
 * the document.
 *
 * @param {{state: ChipState, goal: string|null}} chip
 */
export function chipPresentation(chip) {
  switch (chip.state) {
    case CHIP_STATES.LISTENING:
      return {
        state: CHIP_STATES.LISTENING,
        label: 'listening',
        aria: 'Thera is listening. Open the quick composer.',
        bars: true,
        spinner: false,
        dot: true,
      };
    case CHIP_STATES.EXECUTING:
      return {
        state: CHIP_STATES.EXECUTING,
        label: 'working',
        aria: 'Thera is executing a goal. Open the quick composer.',
        bars: false,
        spinner: true,
        dot: false,
      };
    case CHIP_STATES.GOAL:
      return {
        state: CHIP_STATES.GOAL,
        label: chip.goal ?? 'working',
        aria: `Thera is executing: ${chip.goal ?? 'a goal'}. Open the quick composer.`,
        bars: false,
        spinner: true,
        dot: false,
      };
    default:
      return {
        state: CHIP_STATES.IDLE,
        label: null,
        aria: 'Thera is idle. Open the quick composer.',
        bars: true,
        spinner: false,
        dot: true,
      };
  }
}

/**
 * The accelerator line, or null when there is nothing honest to show.
 *
 * A registered shortcut is the only case that renders the `Ctrl+Space` hint.
 * A refusal renders the platform's own reason instead; an unchecked state
 * (status still loading, or the command failed) renders nothing rather than
 * promising a key that was never registered.
 *
 * @param {{registered: boolean, accelerator: string, reason: string|null}|null|undefined} status
 */
export function shortcutHint(status) {
  if (!status || status.registered !== true) return null;
  return status.accelerator || 'Ctrl+Space';
}

/**
 * The labelled note for a refused accelerator. Names the accelerator and the
 * platform's reason; never claims the key works.
 *
 * @param {{registered: boolean, accelerator: string, reason: string|null}|null|undefined} status
 */
export function shortcutNote(status) {
  if (!status || status.registered === true) return null;
  const accelerator = status.accelerator || 'Ctrl+Space';
  const reason =
    typeof status.reason === 'string' && status.reason.trim().length > 0
      ? status.reason.trim()
      : 'the platform refused it without a reason';
  return `${accelerator} is not available — ${reason}. Click the pill instead.`;
}

/**
 * A failed send keeps the typed goal and says exactly why it was not sent.
 * @param {unknown} err
 */
export function sendFailure(err) {
  return `Not sent — ${errorText(err)}`;
}

/**
 * A failed composer resize is not hidden: the window did not grow, so the
 * page must not pretend the composer opened.
 * @param {unknown} err
 */
export function resizeFailure(err) {
  return `Composer could not open — ${errorText(err)}`;
}

/** @param {unknown} err */
export function errorText(err) {
  if (err === null || err === undefined) return 'the Desktop Shell gave no reason';
  if (typeof err === 'string') return err;
  if (typeof err === 'object' && 'message' in err) return String(err.message);
  return String(err);
}
