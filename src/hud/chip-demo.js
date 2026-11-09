/**
 * Thera — chip demo frames.
 *
 * `?demo=1` on chip.html renders one canned state so the chip can be reviewed
 * (and screenshotted) with no Desktop Shell. Review hooks, matching the
 * approved mockup:
 *
 *   ?demo=1&state=idle|listening|executing|goal
 *   ?demo=1&state=goal&composer=open
 *   ?demo=1&theme=light|dark
 *
 * Demo never writes the first-run marker, never sends a goal, and never
 * claims a real save or a registered accelerator.
 */

/**
 * @param {string} search
 * @returns {{enabled: boolean, state: 'idle'|'listening'|'executing'|'goal', composerOpen: boolean}}
 */
export function demoConfig(search = '') {
  const params = new URLSearchParams(search);
  const rawDemo = params.get('demo');
  const enabled =
    rawDemo !== null &&
    rawDemo.trim().toLowerCase() !== '0' &&
    rawDemo.trim().toLowerCase() !== 'false';
  const raw = params.get('state');
  const state =
    raw === 'listening' || raw === 'executing' || raw === 'goal' ? raw : 'idle';
  return {
    enabled,
    state,
    composerOpen: params.get('composer') === 'open',
  };
}

/**
 * The HudEvent the canned state would arrive as. Idle has no frame at all:
 * the chip is idle precisely because nothing has been heard yet.
 *
 * @param {'idle'|'listening'|'executing'|'goal'} state
 */
export function demoEvent(state) {
  if (state === 'listening') return { state: 'listening' };
  if (state === 'executing') return { state: 'executing', step_index: 1, step_total: 3 };
  if (state === 'goal') {
    return {
      state: 'executing',
      transcript: 'summarise the article open in Chrome',
      step_index: 2,
      step_total: 3,
    };
  }
  return null;
}
